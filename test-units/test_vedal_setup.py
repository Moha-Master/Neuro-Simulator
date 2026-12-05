"""vedal 首次运行初始化（setup wizard）的离线契约。

覆盖：三态判定、INIT 模式中间件、安装密钥滑动窗口（认领/续期/接管/到期/
错 key 限流）、setup 端点会话校验、一次性 commit、启动门与子进程 flag 转发、
LLM 连通性自检，以及 dashboard 向导源码契约。

全部走 TestClient / 直接函数调用，**不打真实端口、不访问真实模块**；时间用
monkeypatch `_setup_now` 推进，绝不 sleep。
"""

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi import HTTPException
from fastapi.testclient import TestClient

from neuro_simulator import config as ns_config
from neuro_simulator.vedal import server as vedal_server

ROOT = Path(__file__).resolve().parents[1]
TAKEOVER_TEXT = "有另一个用户正在进行设置，如果不是你的操作，请立即结束进程并检查设备网络安全"


def _base_config(*, auth_key: str | None = None, include_auth_key: bool = True) -> dict:
    vedal = {"host": "127.0.0.1", "port": 8100, "external_url": "", "log_level": "info"}
    if include_auth_key:
        vedal["auth_key"] = "" if auth_key is None else auth_key
    return {
        "server": {"llm_services": {}, "tts_services": {}},
        "vedal": vedal,
        "neuro_sama": {
            "host": "127.0.0.1",
            "port": 8000,
            "external_url": "",
            "model": "",
            "tts": "null",
            "log_level": "info",
        },
        "stream": {
            "host": "127.0.0.1",
            "port": 8200,
            "external_url": "",
            "log_level": "info",
            "chatbot": {"enabled": True, "model": ""},
        },
    }


class _SetupConfig:
    """带真实 reload 的最小 Config 替身（commit 会写盘并重新读取）。"""

    def __init__(self, data: dict, workdir: Path) -> None:
        self.WORKDIR = workdir
        self.data = data

    def module(self, name: str) -> dict:
        value = self.data.get(name, {})
        return value if isinstance(value, dict) else {}

    def reload(self) -> None:
        self.data = json.loads((self.WORKDIR / "config.json").read_text(encoding="utf-8"))


class _SetupTestCase(unittest.TestCase):
    """公共夹具：临时 workdir + INIT 模式（auth_key 键缺失）+ 假时钟。"""

    def setUp(self) -> None:
        ns_config.reset_runtime_flags()
        self.addCleanup(ns_config.reset_runtime_flags)
        vedal_server._reset_setup_state()
        self.addCleanup(vedal_server._reset_setup_state)
        vedal_server._reset_login_rate_limits()
        self.addCleanup(vedal_server._reset_login_rate_limits)
        vedal_server._managed.clear()
        self.addCleanup(vedal_server._managed.clear)

        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.workdir = Path(self.tmpdir.name)
        self.data = _base_config(include_auth_key=False)
        self.write_config(self.data)
        self.cfg = _SetupConfig(self.data, self.workdir)
        self.fake_now = [1000.0]

        patchers = (
            patch.object(vedal_server, "get_config", lambda: self.cfg),
            patch.object(vedal_server, "module_url", lambda name: None),
            patch.object(vedal_server, "_setup_now", lambda: self.fake_now[0]),
        )
        for item in patchers:
            item.start()
            self.addCleanup(item.stop)
        self.app = vedal_server.create_app()

    def write_config(self, data: dict) -> None:
        (self.workdir / "config.json").write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    def enter(self):
        """进入 TestClient（触发 lifespan：INIT 模式生成安装密钥）。"""
        client = TestClient(self.app)
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        return client

    def key(self) -> str:
        key = vedal_server._setup.key
        self.assertIsNotNone(key, "INIT 模式 lifespan 必须生成安装密钥")
        return key

    def verify(self, client, key: str, ip: str = "203.0.113.1", **kwargs):
        headers = {"x-forwarded-for": ip}
        headers.update(kwargs.pop("headers", {}))
        return client.post("/setup/verify", json={"key": key}, headers=headers)

    def auth(self, ip: str) -> dict:
        return {"X-NS-Setup-Key": self.key(), "x-forwarded-for": ip}

    def login_key(self, client, ip: str) -> str:
        """认领安装密钥并返回它。"""
        key = self.key()
        resp = self.verify(client, key, ip=ip)
        self.assertEqual(resp.status_code, 200, resp.text)
        return key


# ---------- 1. 三态判定 ----------


class TestAuthTriState(unittest.TestCase):
    def test_missing_key_is_uninitialized(self):
        self.assertEqual(
            ns_config.vedal_auth_mode({"vedal": {"host": "x"}}),
            ns_config.AUTH_MODE_UNINITIALIZED,
        )
        # 连 vedal schema 都没有也是未初始化（fail closed）
        self.assertEqual(
            ns_config.vedal_auth_mode({"server": {}}),
            ns_config.AUTH_MODE_UNINITIALIZED,
        )

    def test_empty_key_is_explicitly_disabled(self):
        self.assertEqual(
            ns_config.vedal_auth_mode({"vedal": {"auth_key": ""}}),
            ns_config.AUTH_MODE_DISABLED,
        )

    def test_non_empty_key_is_enabled(self):
        self.assertEqual(
            ns_config.vedal_auth_mode({"vedal": {"auth_key": "secret"}}),
            ns_config.AUTH_MODE_ENABLED,
        )

    def test_non_string_key_fails_closed(self):
        self.assertEqual(
            ns_config.vedal_auth_mode({"vedal": {"auth_key": 123}}),
            ns_config.AUTH_MODE_UNINITIALIZED,
        )

    def test_validate_config_allows_missing_auth_key(self):
        ns_config.validate_config(_base_config(include_auth_key=False))

    def test_effective_mode_honors_flags(self):
        data = _base_config(include_auth_key=False)
        self.assertEqual(ns_config.effective_auth_mode(data), ns_config.AUTH_MODE_UNINITIALIZED)
        ns_config.set_runtime_skip_init_gate(True)
        try:
            self.assertEqual(ns_config.effective_auth_mode(data), ns_config.AUTH_MODE_DISABLED)
        finally:
            ns_config.reset_runtime_flags()
        ns_config.set_runtime_auth_key("cli-key")
        try:
            self.assertEqual(ns_config.effective_auth_mode(data), ns_config.AUTH_MODE_ENABLED)
            self.assertEqual(ns_config.effective_auth_key(data), "cli-key")
        finally:
            ns_config.reset_runtime_flags()

    def test_startup_gate_blocks_only_uninitialized_without_flag(self):
        self.assertTrue(ns_config.init_gate_blocks(_base_config(include_auth_key=False)))
        self.assertFalse(ns_config.init_gate_blocks(_base_config(auth_key="")))
        self.assertFalse(ns_config.init_gate_blocks(_base_config(auth_key="k")))
        ns_config.set_runtime_skip_init_gate(True)
        try:
            self.assertFalse(
                ns_config.init_gate_blocks(_base_config(include_auth_key=False))
            )
        finally:
            ns_config.reset_runtime_flags()


# ---------- 2. INIT 模式中间件 ----------


class TestInitModeMiddleware(_SetupTestCase):
    def test_management_is_locked_even_with_any_bearer(self):
        client = self.enter()
        for path in ("/manage/config", "/manage/modules", "/health", "/manage/state"):
            with self.subTest(path=path):
                self.assertEqual(client.get(path).status_code, 401)
                self.assertEqual(
                    client.get(path, headers={"Authorization": "Bearer anything"}).status_code,
                    401,
                )

    def test_login_is_locked_in_init_mode(self):
        client = self.enter()
        self.assertEqual(client.post("/login", json={"key": "x"}).status_code, 401)

    def test_setup_state_and_static_shell_pass(self):
        client = self.enter()
        state = client.get("/public/setup_state")
        self.assertEqual(state.status_code, 200)
        self.assertEqual(state.json(), {"initialized": False, "key": "active"})
        for path in ("/", "/ui/stream/", "/assets/app.js"):
            with self.subTest(path=path):
                self.assertNotEqual(client.get(path).status_code, 401)

    def test_setup_verify_reaches_the_route(self):
        client = self.enter()
        resp = self.verify(client, "wrong-key")
        self.assertEqual(resp.status_code, 401)
        self.assertEqual(resp.json()["detail"], "invalid setup key")

    def test_setup_state_never_echoes_the_key_value(self):
        client = self.enter()
        key = self.key()
        body = client.get("/public/setup_state").text
        self.assertEqual(set(json.loads(body)), {"initialized", "key"})
        self.assertNotIn(key, body)


# ---------- 3. 安装密钥生命周期 ----------


class TestInstallationKeyLifecycle(_SetupTestCase):
    def test_first_claim_then_same_ip_renewal(self):
        client = self.enter()
        key = self.key()
        resp = self.verify(client, key, ip="10.0.0.1")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(vedal_server._setup.holder_ip, "10.0.0.1")
        self.assertEqual(vedal_server._setup.expires_at, 1000.0 + 600)

        self.fake_now[0] += 120
        resp = self.verify(client, key, ip="10.0.0.1")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(vedal_server._setup.expires_at, 1120.0 + 600)

    def test_long_heartbeat_keeps_key_alive_indefinitely(self):
        client = self.enter()
        key = self.login_key(client, "10.0.0.2")
        # 每次心跳间隔 500s < TTL；累计远超 10 分钟仍有效（纯滑动窗口）
        for _ in range(30):
            self.fake_now[0] += 500
            self.assertEqual(self.verify(client, key, ip="10.0.0.2").status_code, 200)
        self.assertIsNotNone(vedal_server._setup.key)

    def test_different_ip_takes_over_and_old_holder_gets_410(self):
        client = self.enter()
        key = self.login_key(client, "10.0.0.3")
        self.fake_now[0] += 10
        self.assertEqual(self.verify(client, key, ip="10.0.0.4").status_code, 200)
        self.assertEqual(vedal_server._setup.holder_ip, "10.0.0.4")

        old = self.verify(client, key, ip="10.0.0.3")
        self.assertEqual(old.status_code, 410)
        self.assertEqual(old.json()["detail"], TAKEOVER_TEXT)
        # 新持有者继续心跳正常；旧 IP 不会把 holder 抢回来
        self.assertEqual(self.verify(client, key, ip="10.0.0.4").status_code, 200)
        self.assertEqual(vedal_server._setup.holder_ip, "10.0.0.4")

    def test_wrong_key_does_not_change_holder_or_expiry(self):
        client = self.enter()
        self.login_key(client, "10.0.0.5")
        holder, expires = vedal_server._setup.holder_ip, vedal_server._setup.expires_at
        resp = self.verify(client, "not-the-key", ip="10.0.0.5")
        self.assertEqual(resp.status_code, 401)
        self.assertEqual(vedal_server._setup.holder_ip, holder)
        self.assertEqual(vedal_server._setup.expires_at, expires)

    def test_wrong_key_counts_toward_the_login_bucket(self):
        client = self.enter()
        for _ in range(vedal_server.LOGIN_RATE_LIMIT):
            self.assertEqual(self.verify(client, "wrong", ip="10.0.0.6").status_code, 401)
        self.assertEqual(
            self.verify(client, "wrong", ip="10.0.0.6").status_code,
            429,
            "安装密钥错 key 必须复用 /login 的按 IP 令牌桶",
        )

    def test_expiry_destroys_key_and_setup_state_reports_expired(self):
        client = self.enter()
        key = self.login_key(client, "10.0.0.7")
        self.fake_now[0] += vedal_server.SETUP_KEY_TTL_S + 1
        self.assertEqual(self.verify(client, key, ip="10.0.0.7").status_code, 410)
        self.assertIsNone(vedal_server._setup.key)
        state = client.get("/public/setup_state").json()
        self.assertEqual(state, {"initialized": False, "key": "expired"})

    def test_restart_regenerates_a_new_key(self):
        self.enter()
        old = self.key()
        new = vedal_server._generate_setup_key()
        self.assertNotEqual(new, old)
        self.assertEqual(vedal_server._setup.holder_ip, None)
        self.assertEqual(vedal_server._setup.key, new)

    def test_no_key_is_generated_when_disabled_or_enabled(self):
        ns_config.set_runtime_skip_init_gate(True)
        try:
            client = self.enter()
            self.assertIsNone(vedal_server._setup.key)
            self.assertEqual(client.get("/public/setup_state").json(), {"initialized": True})
        finally:
            ns_config.reset_runtime_flags()


# ---------- 4. setup 受保护端点的会话校验 ----------


class TestSetupSessionEndpoints(_SetupTestCase):
    def test_config_returns_same_payload_shape_as_manage_config(self):
        client = self.enter()
        self.login_key(client, "10.0.0.10")
        resp = client.get("/setup/config", headers=self.auth("10.0.0.10"))
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(set(body), {"config", "usage"})
        self.assertIn("vedal", body["config"])
        self.assertIn("llm", body["usage"])

    def test_config_rejects_missing_wrong_and_displaced_sessions(self):
        client = self.enter()
        self.login_key(client, "10.0.0.11")
        self.assertEqual(client.get("/setup/config").status_code, 401)
        self.assertEqual(
            client.get("/setup/config", headers={"X-NS-Setup-Key": "wrong"}).status_code,
            401,
        )
        # 另一个 IP 没有接管前只是非持有者 -> 410
        self.assertEqual(
            client.get("/setup/config", headers=self.auth("10.0.0.12")).status_code,
            410,
        )
        # 正确接管后，旧 holder 的会话失效
        self.assertEqual(
            self.verify(client, self.key(), ip="10.0.0.12").status_code, 200
        )
        old = client.get("/setup/config", headers=self.auth("10.0.0.11"))
        self.assertEqual(old.status_code, 410)
        self.assertEqual(old.json()["detail"], TAKEOVER_TEXT)

    def test_tts_and_llm_test_require_a_live_session(self):
        client = self.enter()
        self.login_key(client, "10.0.0.13")
        for path, body in (
            ("/setup/tts-test", {"region": "eastasia", "key": "k"}),
            ("/setup/llm-test", {"base_url": "http://x/v1", "model": "m"}),
        ):
            with self.subTest(path=path):
                self.assertEqual(client.post(path, json=body).status_code, 401)
                self.assertEqual(
                    client.post(
                        path, json=body, headers={"X-NS-Setup-Key": "wrong"}
                    ).status_code,
                    401,
                )
                self.assertEqual(
                    client.post(path, json=body, headers=self.auth("10.0.0.14")).status_code,
                    410,
                )

    def test_verify_accepts_body_key_as_documented(self):
        client = self.enter()
        key = self.key()
        resp = client.post(
            "/setup/verify", json={"key": key}, headers={"x-forwarded-for": "10.0.0.15"}
        )
        self.assertEqual(resp.status_code, 200)


# ---------- 5. /setup/commit ----------


class TestSetupCommit(_SetupTestCase):
    def test_commit_writes_file_destroys_key_and_locks_setup(self):
        client = self.enter()
        key = self.login_key(client, "10.0.0.20")
        new_config = _base_config(auth_key="new-admin-key")
        new_config["neuro_sama"]["model"] = ""
        resp = client.post(
            "/setup/commit",
            json={"key": key, "config": new_config},
            headers={"X-NS-Setup-Key": key, "x-forwarded-for": "10.0.0.20"},
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        self.assertEqual(resp.json(), {"status": "ok"})

        on_disk = json.loads((self.workdir / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(on_disk["vedal"]["auth_key"], "new-admin-key")
        self.assertIsNone(vedal_server._setup.key)
        self.assertIsNone(vedal_server._setup.holder_ip)
        # 已初始化：setup 端点恒 410（中间件对 /setup/* 整体放行，路由自校验）
        self.assertEqual(
            client.get("/setup/config", headers={"X-NS-Setup-Key": key}).status_code,
            410,
        )
        self.assertEqual(client.get("/public/setup_state").json(), {"initialized": True})

    def test_commit_validation_failure_keeps_disk_untouched(self):
        client = self.enter()
        key = self.login_key(client, "10.0.0.21")
        before = (self.workdir / "config.json").read_text(encoding="utf-8")
        bad = _base_config(auth_key="k")
        bad["neuro_sama"]["model"] = "ghost-service"
        resp = client.post(
            "/setup/commit",
            json={"key": key, "config": bad},
            headers={"X-NS-Setup-Key": key, "x-forwarded-for": "10.0.0.21"},
        )
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(
            (self.workdir / "config.json").read_text(encoding="utf-8"), before
        )
        self.assertIsNotNone(vedal_server._setup.key, "校验失败不得销毁安装密钥")

    def test_commit_outside_init_mode_is_410(self):
        self.cfg.data = _base_config(auth_key="")
        client = self.enter()
        resp = client.post("/setup/commit", json={"config": _base_config(auth_key="")})
        self.assertEqual(resp.status_code, 410)

    def test_commit_requires_a_live_session(self):
        client = self.enter()
        self.login_key(client, "10.0.0.22")
        body = {"config": _base_config(auth_key="k")}
        self.assertEqual(client.post("/setup/commit", json=body).status_code, 401)
        self.assertEqual(
            client.post(
                "/setup/commit", json=body, headers={"X-NS-Setup-Key": "wrong"}
            ).status_code,
            401,
        )


# ---------- 6. INIT 模式 module_run ----------


class TestModuleRunGate(_SetupTestCase):
    def test_module_run_returns_409_in_init_mode(self):
        """直接调用路由函数：INIT 模式下中间件先 401，HTTP 层到不了这里；
        路由层的 409 是给"旁路后仍被调用"的防御，语义必须钉住。"""
        endpoint = next(
            route.endpoint
            for route in self.app.routes
            if getattr(route, "path", "") == "/manage/module_run/{module_name}"
        )
        with self.assertRaises(HTTPException) as ctx:
            asyncio.run(endpoint("neuro_sama"))
        self.assertEqual(ctx.exception.status_code, 409)
        self.assertIn("设置向导", ctx.exception.detail)


# ---------- 7. 子进程 flag 转发 ----------


class _FakeProc:
    pid = 4321
    returncode = None

    def poll(self):
        return None


class TestSubprocessFlagForwarding(_SetupTestCase):
    def _run(self) -> list[str]:
        captured: list[list[str]] = []
        calls = {"n": 0}

        def fake_popen(command):
            captured.append(list(command))
            return _FakeProc()

        async def reachable(url):
            # 第一次（启动前探测）必须 False，否则 _run_module 判"已在运行"；
            # 进循环后的第二次 True = 健康检查通过。
            calls["n"] += 1
            return calls["n"] > 1

        async def no_sleep(_seconds):
            return None

        with patch.object(vedal_server.subprocess, "Popen", fake_popen), patch.object(
            vedal_server, "_live_pid", lambda name: None
        ), patch.object(vedal_server, "_is_reachable", reachable), patch.object(
            vedal_server.asyncio, "sleep", no_sleep
        ):
            asyncio.run(vedal_server._run_module("neuro_sama"))
        self.assertEqual(len(captured), 1)
        return captured[0]

    def test_forwards_skip_init_gate_with_auth_key_flag(self):
        ns_config.set_runtime_auth_key("cli-key")
        command = self._run()
        self.assertIn("--skip-init-gate", command)

    def test_forwards_skip_init_gate_with_skip_flag(self):
        ns_config.set_runtime_skip_init_gate(True)
        command = self._run()
        self.assertIn("--skip-init-gate", command)

    def test_no_flag_means_no_forwarding(self):
        command = self._run()
        self.assertNotIn("--skip-init-gate", command)


# ---------- 8. LLM 连通性测试 ----------


class _FakeResponse:
    def __init__(self, status_code=200, text=""):
        self.status_code = status_code
        self.text = text


class _FakeHttpCtx:
    def __init__(self, *, response=None, error=None):
        self.response = response
        self.error = error
        self.url = None
        self.kwargs = None

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, **kwargs):
        self.url = url
        self.kwargs = kwargs
        if self.error is not None:
            raise self.error
        return self.response


class TestLlmTestEndpoint(_SetupTestCase):
    def setUp(self) -> None:
        super().setUp()
        # /manage/llm-test 是管理端点：用"已初始化、显式关闭鉴权"模式访问
        self.cfg.data = _base_config(auth_key="")

    def _post(self, body, *, response=None, error=None):
        ctx = _FakeHttpCtx(response=response, error=error)
        client = self.enter()
        with patch.object(httpx, "AsyncClient", return_value=ctx):
            resp = client.post("/manage/llm-test", json=body)
        return resp, ctx

    def test_success_shape_and_request(self):
        resp, ctx = self._post(
            {
                "base_url": "http://127.0.0.1:11434/v1/",
                "api_key": "super-secret-llm",
                "model": "llama3",
                "api_extra_body": {"temperature": 0},
            },
            response=_FakeResponse(200, "{}"),
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["status"], 200)
        self.assertIn("duration_ms", body)
        self.assertEqual(ctx.url, "http://127.0.0.1:11434/v1/chat/completions")
        self.assertEqual(ctx.kwargs["headers"]["Authorization"], "Bearer super-secret-llm")
        sent = ctx.kwargs["json"]
        self.assertEqual(sent["max_tokens"], 1)
        self.assertEqual(sent["messages"], [{"role": "user", "content": "ping"}])
        self.assertEqual(sent["model"], "llama3")
        self.assertEqual(sent["temperature"], 0)
        # 响应绝不回显 api_key
        self.assertNotIn("super-secret-llm", resp.text)

    def test_upstream_error_is_reported_not_raised(self):
        resp, _ = self._post(
            {"base_url": "http://127.0.0.1:11434/v1", "model": "m"},
            response=_FakeResponse(404, "model not found"),
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertFalse(body["ok"])
        self.assertEqual(body["status"], 404)
        self.assertIn("404", body["detail"])

    def test_timeout_degrades_to_readable_detail(self):
        resp, _ = self._post(
            {"base_url": "https://api.example.com/v1", "model": "m"},
            error=httpx.ReadTimeout("timed out"),
        )
        body = resp.json()
        self.assertFalse(body["ok"])
        self.assertIn("ReadTimeout", body["detail"])

    def test_rejects_non_http_scheme_without_request(self):
        resp, ctx = self._post({"base_url": "file:///etc/passwd", "model": "m"})
        self.assertEqual(resp.status_code, 400)
        self.assertIsNone(ctx.url)

    def test_requires_model(self):
        resp, ctx = self._post({"base_url": "http://127.0.0.1:11434/v1"})
        self.assertEqual(resp.status_code, 400)
        self.assertIsNone(ctx.url)


# ---------- 9. 静态契约 ----------


class TestSetupContracts(unittest.TestCase):
    def test_example_config_has_no_auth_key(self):
        text = (ROOT / "server" / "neuro_simulator" / "config.json.example").read_text(
            encoding="utf-8"
        )
        self.assertNotIn('"auth_key"', text)
        self.assertIn('"vedal"', text)

    def test_dashboard_setup_page_source_contract(self):
        source = (ROOT / "dashboard" / "src" / "pages" / "setup.vue").read_text(
            encoding="utf-8"
        )
        for needle in ("/public/setup_state", "/setup/verify", "/setup/commit"):
            self.assertIn(needle, source)
        self.assertIn("SETUP_HEARTBEAT_MS = 30000", source)
        self.assertIn(TAKEOVER_TEXT, source)

    def test_setup_endpoints_registered_before_proxy(self):
        app = vedal_server.create_app()
        paths = [getattr(route, "path", "") for route in app.routes]
        proxy = next(
            i for i, p in enumerate(paths) if p.startswith("/manage/{module}")
        )
        for path in (
            "/public/setup_state",
            "/setup/verify",
            "/setup/config",
            "/setup/tts-test",
            "/setup/llm-test",
            "/setup/commit",
            "/manage/llm-test",
        ):
            with self.subTest(path=path):
                self.assertIn(path, paths)
                self.assertLess(paths.index(path), proxy)


if __name__ == "__main__":
    unittest.main()

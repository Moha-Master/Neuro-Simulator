"""vedal 服务端：托管 dashboard + /manage 管理接口 + /health。

与 dashboard 的通信协议（同域 HTTP，dashboard 由本模块静态托管）：
- POST /login                     一次性 key 换会话 cookie（公开；失败按来源 IP 限流）
- POST /logout                    清除会话 cookie（受保护：需已认证）
- GET  /public/modules_status     匿名模块存活针眼：只有 name -> bool（无 url/pid/error）
- GET  /public/stream_view        匿名观看页针眼：只投影 live/标题/观众数等消费字段
- GET  /public/setup_state        匿名启动判定针眼：{initialized, key: active|expired}（永不回显 key 值）
- GET  /health                    健康检查（**锁内**：payload 含各模块 url，属侦察面）
- GET  /manage/state              各模块状态机投影的全景聚合（并发扇出，原样透传）
- GET  /manage/config             取 config.json 结构化内容 + 服务反查表
- PUT  /manage/config             提交结构化 config -> 悬空引用清理 -> 校验 -> 写盘 -> 按变动 schema 热重载
- POST /manage/config/reload-all  向所有模块和 vedal 自身执行 reload
- POST /manage/tts/test           azure TTS 凭据自检（固定话术合成一句，不读不写配置）
- POST /manage/llm-test           OpenAI 风格 LLM 连通性自检（max_tokens=1，不读不写配置）
- GET  /manage/modules            各模块状态（url/可达性/PID/是否由 vedal 托管）
- POST /manage/module_run/<module_name>    以子进程方式启动模块（python -m neuro_simulator.<module>.main --dir <workdir>）
- POST /manage/module_stop/<module_name>   停止模块（托管进程直接发信号；外部实例经 <workdir>/<module>.pid 定位）
- POST /manage/module_restart/<module_name> 重启
- GET  /manage/vedal/logs[/events]     vedal 自己的内存日志（活体；形状与其它模块经代理的一致）
- GET  /manage/logs/<module>           读某模块磁盘日志的尾部（死档；进程不在了也能读）
- POST /setup/verify              安装密钥验证/心跳（同 IP 续期；不同 IP 接管；错 key 按 IP 限流）
- GET  /setup/config              设置向导读取全量配置（需有效 setup 会话；payload 同 /manage/config）
- POST /setup/tts-test            设置向导内的 TTS 试听（会话自校验后转调 /manage/tts/test 的实现）
- POST /setup/llm-test            设置向导内的 LLM 连通性测试（会话自校验后转调 /manage/llm-test 的实现）
- POST /setup/commit              一次性原子提交向导配置 -> 写盘 -> 销毁安装密钥 -> vedal reload
- /manage/<module>/<path...>      代理到目标模块的 <path...>（完整路径转发；
                                    模块名 = config.json 中的 schema 名；
                                    模块 URL = external_url 或 http://{host}:{port}；
                                    响应为 text/event-stream 时逐块流式透传，
                                    其余照旧缓冲后整体返回）

**首次运行初始化（setup wizard）**：config 中**没有** `vedal.auth_key` 键时进入
INIT 模式——管理面（含 /login）对所有人 401，只有 `/setup/*` 与
`/public/setup_state` 放行；lifespan 生成一次性安装密钥打印到控制台。`/setup/*`
由中间件整体放行到路由层自校验，避免在受保护端点上开第二套鉴权分支。
`--skip-init-gate` / `--auth-key` 是**启动门护栏，不是安全边界**（见 AGENTS.md）。

各模块是独立进程（各自一个 uvicorn + 独立可执行入口）；模块启动时写
<workdir>/<module>.pid（见 pidfile.py），因此 vedal 能管理任何入口启动的
实例（命令行手动、子进程托管、甚至 vedal 重启前遗留的）。vedal 自身不接受被
自身管理（run/stop/restart 返回 400）。

**日志由进程自己写**（见 log_kit.py）：每个入口在 main() 里把 stdout/stderr 套一层
tee 落到 <workdir>/logs/<模块名>.log，所以手动跑的实例与 vedal 托管的实例都有日志，
vedal 不再重定向子进程输出（否则每行双写）。代价是：进程在装 tee 之前（import 期）
就崩的话，日志文件是空的——那种情况的 traceback 只在 vedal 的终端里。
"""

import asyncio
import base64
import importlib.util
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.staticfiles import StaticFiles

from .. import log_kit, pidfile
from ..config import (
    AUTH_MODE_UNINITIALIZED,
    CONFIG_FILENAME,
    SERVER_SCHEMA,
    effective_auth_key,
    effective_auth_mode,
    get_config,
    init_gate_blocks,
    runtime_auth_key,
    runtime_skip_init_gate,
    service_usage,
    sweep_dangling_refs,
    validate_config,
)
from ..config import module_url as _module_url

# ---------- 模块子进程托管 ----------


@dataclass
class _ManagedModule:
    proc: subprocess.Popen
    log_path: Path


_managed: dict[str, _ManagedModule] = {}


def _module_entry_available(name: str) -> bool:
    """模块是否具备约定入口 neuro_simulator.<name>.main。"""
    try:
        return importlib.util.find_spec(f"neuro_simulator.{name}.main") is not None
    except (ImportError, ValueError):
        return False


async def _is_reachable(url: Optional[str]) -> bool:
    if not url:
        return False
    try:
        async with httpx.AsyncClient(timeout=3) as client:
            r = await client.get(f"{url}/health")
            return r.status_code == 200
    except httpx.HTTPError:
        return False


async def _module_reachable(name: str) -> bool:
    """模块可达性：`/manage/modules` 与匿名 `/public/modules_status` 共用的判定。

    vedal 自身不发起 HTTP 探测（会递归），能响应即视为可达。
    """
    if name == "vedal":
        return True
    return await _is_reachable(module_url(name))


def _log_tail(module_name: str, pid: int) -> str:
    """某次运行（按 pid）在磁盘上留下的输出末尾，用于启动失败的 detail。

    磁盘文件是跨运行追加的（进程死后它是唯一证据，绝不能启动时截断），所以必须按
    **运行分隔行**取本次那一段：否则进程秒崩、一行没写时，detail 会端出上一个运行的
    尾巴冒充本次崩溃原因——这是旧实现真实踩过的坑（旧代码用追加模式读整个文件）。
    """
    return log_kit.read_run_tail(get_config().WORKDIR, module_name, pid)



def _live_pid(module_name: str) -> Optional[int]:
    """模块当前存活 PID：优先 PID 文件（覆盖任何入口启动的实例）。"""
    return pidfile.read_pid_file(get_config().WORKDIR, module_name)


def _signal(pid: int, sig: int) -> None:
    try:
        os.kill(pid, sig)
    except ProcessLookupError:
        pass


async def _stop_module(module_name: str) -> dict[str, Any]:
    """停止模块：托管进程走 Popen；其它实例经 PID 文件定位后发信号。"""
    cfg = get_config()
    entry = _managed.get(module_name)

    # 1) 由 vedal 子进程托管：直接 terminate/kill
    if entry is not None and entry.proc.poll() is None:
        proc = entry.proc
        _managed.pop(module_name, None)
        proc.terminate()
        try:
            await asyncio.wait_for(asyncio.to_thread(proc.wait), timeout=8)
        except asyncio.TimeoutError:
            proc.kill()
            await asyncio.to_thread(proc.wait)
        pidfile.remove_pid_file(cfg.WORKDIR, module_name)
        print(f"[vedal] module {module_name} stopped (pid={proc.pid}, managed)", flush=True)
        return {"status": "stopped", "module": module_name, "pid": proc.pid}
    if entry is not None:
        _managed.pop(module_name, None)  # 注册表里的进程已死，清理

    # 2) 任何入口启动的实例：经 PID 文件定位
    pid = _live_pid(module_name)
    if pid is not None:
        _signal(pid, signal.SIGTERM)
        for _ in range(16):
            if not pidfile.pid_alive(pid):
                break
            await asyncio.sleep(0.5)
        if pidfile.pid_alive(pid):
            _signal(pid, signal.SIGKILL)
            await asyncio.sleep(0.5)
        pidfile.remove_pid_file(cfg.WORKDIR, module_name)
        print(f"[vedal] module {module_name} stopped (pid={pid}, via pidfile)", flush=True)
        return {"status": "stopped", "module": module_name, "pid": pid}

    # 3) 既无 PID 文件又不可达：未运行；可达但无 PID：拒绝
    if await _is_reachable(module_url(module_name)):
        raise HTTPException(
            status_code=409,
            detail=f"module {module_name} 正在运行但没有 {module_name}.pid 文件，无法定位 PID，请手动停止",
        )
    return {"status": "not_running"}


async def _run_module(module_name: str) -> dict[str, Any]:
    """以子进程方式启动模块并等待健康检查通过。"""
    cfg = get_config()
    existing = _managed.get(module_name)
    if existing is not None and existing.proc.poll() is None:
        raise HTTPException(status_code=409, detail=f"module {module_name} 已在运行 (pid={existing.proc.pid})")
    if existing is not None:
        _managed.pop(module_name, None)

    pid = _live_pid(module_name)
    if pid is not None:
        raise HTTPException(status_code=409, detail=f"module {module_name} 已在运行 (pid={pid})")
    if await _is_reachable(module_url(module_name)):
        raise HTTPException(
            status_code=409,
            detail=f"module {module_name} 已在运行但没有 {module_name}.pid 文件，无法启动新实例",
        )

    log_path = log_kit.log_path(cfg.WORKDIR, module_name)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    # **不再重定向子进程 stdout**：日志由进程自己 tee（log_kit），vedal 再指一次就是
    # 每行双写。子进程继承 vedal 的 stdout，操作者终端照样看得见它的输出。
    command = [
        sys.executable,
        "-m",
        f"neuro_simulator.{module_name}.main",
        "--dir",
        str(cfg.WORKDIR),
    ]
    # vedal 自己带 --auth-key / --skip-init-gate 时，子进程统一降级转发
    # --skip-init-gate：子进程不消费 key 值，只需要知道"启动门已由 vedal 旁路"。
    if runtime_auth_key() or runtime_skip_init_gate():
        command.append("--skip-init-gate")
    proc = subprocess.Popen(command)
    _managed[module_name] = _ManagedModule(proc=proc, log_path=log_path)
    print(f"[vedal] module {module_name} started (pid={proc.pid}, log={log_path})", flush=True)

    # 等待启动：最多 10s，进程退出即报失败（附日志尾部），健康检查通过即成功
    for _ in range(20):
        await asyncio.sleep(0.5)
        if proc.poll() is not None:
            _managed.pop(module_name, None)
            raise HTTPException(
                status_code=500,
                detail=f"module {module_name} 启动后退出 (code={proc.returncode}): {_log_tail(module_name, proc.pid)}",
            )
        if await _is_reachable(module_url(module_name)):
            return {"status": "started", "module": module_name, "pid": proc.pid}
    return {
        "status": "started_unverified",
        "module": module_name,
        "pid": proc.pid,
        "detail": f"进程存活但 10s 内健康检查未通过，见 dashboard 的 Logs 页或 {log_path}",
    }


def _module_names() -> list[str]:
    """config.json 中的模块名列表（除全局 server schema 外的一切顶层 schema）。"""
    return [name for name in get_config().data if name != SERVER_SCHEMA]


def module_url(name: str) -> Optional[str]:
    """模块访问 URL（实现在共享 config.module_url：external_url 优先，其次 host/port）。"""
    return _module_url(get_config(), name)


# 磁盘日志一次最多给多少：这是死档阅读窗口，比内存端点的夹取更宽（文件可以整体比
# 内存上限大得多），但仍要有界——不能把一个可能上百 MB 的历史甩给浏览器。
DISK_READ_MAX_BYTES = 2 * 1024 * 1024

# 状态机投影的读超时：模块的 provider 是同步无 I/O 的，2s 足够；这是聚合层的
# 观测纪律，不进 config（改它没有业务含义，只会让 dashboard 更慢）。
STATE_TIMEOUT_S = 2.0

# TTS 凭据自检（POST /manage/tts/test）：文本固定，端点不是自由合成入口。
TTS_TEST_TEXT = "Someone tell Vedal there is a problem with my AI."
TTS_TEST_TIMEOUT_S = 15.0
# region 拼进 host `{region}.tts.speech.microsoft.com`：只许小写字母/数字/连字符，
# 挡掉 `.`、`/`、`@` 一类主机劫持。
_AZURE_REGION_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")

# 各模块状态投影的路径由模块自己定（neuro 是 /status，stream 是 /stream/status），
# 这里只做"按约定拼 URL"的小表；未来模块默认按 /status 处理。
_MODULE_STATUS_PATHS = {
    "neuro_sama": "/status",
    "stream": "/stream/status",
}

# ---------- 单 key 认证（vedal 是唯一信任边界） ----------
#
# 一把钥匙装在 vedal：config `vedal.auth_key`。三态见 config.py：
# 键缺失 = 未初始化（setup 向导） / "" = 显式关闭 / 非空 = 启用。
# key 是不透明字符串，比较一律 secrets.compare_digest（避免时序侧信道）。

AUTH_COOKIE = "ns_auth"
AUTH_COOKIE_MAX_AGE = 30 * 24 * 3600  # 30 天；浏览器会话 cookie 的上限
LOGIN_RATE_LIMIT = 10  # 每 IP 每窗口允许的失败次数
LOGIN_RATE_WINDOW_S = 60.0  # 令牌桶窗口：10 次 / 60s
_LOGIN_RATE_PER_S = LOGIN_RATE_LIMIT / LOGIN_RATE_WINDOW_S

# ---------- 首次运行初始化：一次性安装密钥 ----------
#
# 纯滑动窗口，无绝对寿命上限：每次有效 verify（首次认领 / 心跳）把到期时刻推到
# now + TTL；心跳只要持续，key 永久有效。停跳 TTL 后销毁且**不自动再生**，
# 唯一恢复 = 重启 vedal（重新生成打印）或 `--skip-init-gate`。
# 状态全部在内存：进程重启 = 新一轮安装（旧 key 永不复活）。
SETUP_KEY_TTL_S = 10 * 60.0
SETUP_TAKEOVER_DETAIL = "有另一个用户正在进行设置，如果不是你的操作，请立即结束进程并检查设备网络安全"
SETUP_EXPIRED_DETAIL = "设置已作废，请重启 vedal 获取新安装密钥"
SETUP_GONE_DETAIL = "vedal 已完成初始化，设置向导不可用"


@dataclass
class _SetupState:
    key: Optional[str] = None
    expires_at: float = 0.0
    holder_ip: Optional[str] = None
    # 被接管过的 IP：它们下一次带正确 key 也收到 410，而不是把 holder 抢回来
    # （否则两个浏览器会无限互相接管，谁都看不到"另一个用户"的警示）。
    displaced: set[str] = field(default_factory=set)


_setup = _SetupState()


def _setup_now() -> float:
    """安装密钥时钟（monotonic；测试 monkeypatch 这个函数而不是 sleep）。"""
    return time.monotonic()


def _reset_setup_state() -> None:
    """清空初始化状态（测试用）。"""
    _setup.key = None
    _setup.expires_at = 0.0
    _setup.holder_ip = None
    _setup.displaced = set()


def _generate_setup_key() -> str:
    """生成并打印一次性安装密钥（仅 INIT 模式调用）。"""
    key = secrets.token_hex(16)
    _setup.key = key
    _setup.expires_at = _setup_now() + SETUP_KEY_TTL_S
    _setup.holder_ip = None
    _setup.displaced = set()
    print(
        f"[vedal] 设置密钥: {key}（10 分钟内未验证即作废；作废后需重启 vedal 重新生成）",
        flush=True,
    )
    return key


def _destroy_setup_key() -> None:
    """销毁安装密钥与持有记录（到期 / commit 成功后）。"""
    _setup.key = None
    _setup.expires_at = 0.0
    _setup.holder_ip = None
    _setup.displaced = set()


def _setup_key_active() -> bool:
    """安装密钥是否仍有效；到期即销毁（不自动再生）。"""
    if _setup.key is None:
        return False
    if _setup_now() >= _setup.expires_at:
        _destroy_setup_key()
        return False
    return True


def _auth_mode() -> str:
    """当前进程的合成鉴权模式（flag > 三态）。"""
    cfg = _current_config()
    if cfg is None:
        # 生产入口一定先 init_config（main）；这里只兜测试/异常路径，保持旧行为。
        return "disabled"
    return effective_auth_mode(cfg)


def _current_config():
    try:
        return get_config()
    except RuntimeError:
        return None


def _json_or_none(payload: Any) -> Optional[dict]:
    return payload if isinstance(payload, dict) else None


def _setup_submitted_key(request: Request, payload: Any = None) -> str:
    """setup 会话凭证：统一用 `X-NS-Setup-Key` 头；body.key 作为兼容回退。"""
    header = request.headers.get("x-ns-setup-key", "")
    if header.strip():
        return header.strip()
    body = _json_or_none(payload)
    if body is not None:
        value = body.get("key")
        if isinstance(value, str):
            return value
    return ""


def _setup_verify_ip(request: Request, submitted: str) -> tuple[int, str]:
    """安装密钥验证/心跳的纯逻辑（不做 HTTP 组装）。

    返回 (status, detail)：
    - key 不对 -> 401（计入 /login 同一按 IP 令牌桶，超限 429）；
    - 会话到期 -> 410（销毁、不自动再生）；
    - holder 为空 -> 认领；同 IP -> 续期；不同 IP -> 接管并把旧 holder 标记
      displaced，旧 holder 下一次请求 410。
    """
    ip = _client_ip(request)
    if not _setup_key_active():
        return 410, SETUP_EXPIRED_DETAIL
    if not submitted or not _setup.key or not _secret_equal(submitted, _setup.key):
        # 错 key 绝不改变 holder / 绝不续期；只消耗限流桶。
        if not _login_attempt_allowed(ip):
            return 429, "too many failed attempts"
        return 401, "invalid setup key"
    if _setup.holder_ip is None:
        _setup.holder_ip = ip
    elif _setup.holder_ip != ip:
        if ip in _setup.displaced:
            return 410, SETUP_TAKEOVER_DETAIL
        _setup.displaced.add(_setup.holder_ip)
        _setup.holder_ip = ip
    _setup.expires_at = _setup_now() + SETUP_KEY_TTL_S
    return 200, ""


def _setup_session_error(request: Request, payload: Any = None) -> Optional[tuple[int, str]]:
    """受保护 setup 端点的会话校验：无 key/错 key 401，被接管/到期 410。"""
    if not _setup_key_active():
        return 410, SETUP_EXPIRED_DETAIL
    submitted = _setup_submitted_key(request, payload)
    if not submitted or not _setup.key or not _secret_equal(submitted, _setup.key):
        return 401, "setup session invalid"
    if _setup.holder_ip != _client_ip(request):
        return 410, SETUP_TAKEOVER_DETAIL
    return None


def _setup_error(status: int, detail: str) -> JSONResponse:
    return JSONResponse({"detail": detail}, status_code=status)


def _persist_config(cfg, new_config: dict) -> None:
    """把全量配置写回 config.json（PUT /manage/config 与 /setup/commit 共用）。

    先写同目录临时文件再 os.replace：写一半崩溃不会留下半个 config.json。
    """
    path = cfg.WORKDIR / CONFIG_FILENAME
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(new_config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


# ---------- LLM 连通性自检（Services 卡与 setup 向导共用） ----------

LLM_TEST_TIMEOUT_S = 15.0
LLM_TEST_PROMPT = "ping"


def _llm_test_timeout(value: Any) -> float:
    try:
        timeout = float(value)
    except (TypeError, ValueError):
        return LLM_TEST_TIMEOUT_S
    return timeout if timeout > 0 else LLM_TEST_TIMEOUT_S


def _valid_http_url(value: str) -> bool:
    """base_url 只要求 http(s) scheme + host（loopback 是本地 ollama 的正当用例）。"""
    try:
        parts = urlsplit(value)
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and bool(parts.netloc)


async def _run_llm_test(payload: dict) -> dict[str, Any]:
    """打一次 OpenAI 风格 `POST {base_url}/chat/completions`（max_tokens=1）。

    `/manage/llm-test` 与 `/setup/llm-test` 共用同一实现（"一条路径一个语义"）。
    HTTP 恒 200：上游失败是自检结果，不是 vedal 的失败。响应与日志**绝不回显
    api_key**（只放在请求头里，detail 只引用状态码与上游正文）。
    """
    base_url = str(payload.get("base_url") or "").strip()
    model = str(payload.get("model") or "").strip()
    api_key = str(payload.get("api_key") or "")
    extra = payload.get("api_extra_body") or {}
    if not base_url:
        raise HTTPException(status_code=400, detail="base_url 不能为空")
    if not _valid_http_url(base_url):
        raise HTTPException(status_code=400, detail="base_url 必须是 http(s) URL")
    if not model:
        raise HTTPException(status_code=400, detail="model 不能为空")
    if not isinstance(extra, dict):
        raise HTTPException(status_code=400, detail="api_extra_body 必须是 JSON 对象")

    body: dict[str, Any] = dict(extra)
    # 固定字段放在 extra 之后：自检语义不允许被 extra_body 改成流式/多 token。
    body.update(
        {
            "model": model,
            "messages": [{"role": "user", "content": LLM_TEST_PROMPT}],
            "max_tokens": 1,
        }
    )
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    url = f"{base_url.rstrip('/')}/chat/completions"
    timeout = _llm_test_timeout(payload.get("timeout"))
    started = time.monotonic()
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(url, json=body, headers=headers)
    except httpx.HTTPError as e:
        return {
            "ok": False,
            "duration_ms": int((time.monotonic() - started) * 1000),
            "detail": f"{type(e).__name__}: {e or '无法连接'}",
        }
    duration_ms = int((time.monotonic() - started) * 1000)
    if resp.status_code != 200:
        text = (resp.text or "").strip()[:180] or "(空响应体)"
        return {
            "ok": False,
            "status": resp.status_code,
            "detail": f"HTTP {resp.status_code}: {text}",
            "duration_ms": duration_ms,
        }
    return {"ok": True, "status": resp.status_code, "duration_ms": duration_ms}


def _tts_test_payload(region: str, key: str) -> dict[str, Any]:
    """azure TTS 凭据自检的校验与请求构造（两个端点共用，行为不变）。"""
    region = region.strip().lower()
    key = key.strip()
    if not _AZURE_REGION_RE.fullmatch(region):
        raise HTTPException(
            status_code=400,
            detail="region 格式无效（示例：eastasia、southeastasia、westus2）",
        )
    if not key:
        raise HTTPException(status_code=400, detail="key 不能为空")
    ssml = (
        '<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="en-US">'
        '<voice name="en-US-AshleyNeural">'
        f'<prosody pitch="+25%">{TTS_TEST_TEXT}</prosody>'
        "</voice></speak>"
    )
    url = f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1"
    return {"region": region, "key": key, "ssml": ssml, "url": url}


async def _run_tts_test(region: str, key: str) -> dict[str, Any]:
    prepared = _tts_test_payload(region, key)
    started = time.monotonic()
    try:
        async with httpx.AsyncClient(timeout=TTS_TEST_TIMEOUT_S) as client:
            resp = await client.post(
                prepared["url"],
                content=prepared["ssml"].encode("utf-8"),
                headers={
                    "Ocp-Apim-Subscription-Key": prepared["key"],
                    "Content-Type": "application/ssml+xml",
                    "X-Microsoft-OutputFormat": "audio-16khz-32kbitrate-mono-mp3",
                    "User-Agent": "neuro-simulator-vedal",
                },
            )
    except httpx.HTTPError as e:
        return {
            "ok": False,
            "detail": f"{type(e).__name__}: {e or '无法连接（region 名可能不存在）'}",
            "duration_ms": int((time.monotonic() - started) * 1000),
        }
    duration_ms = int((time.monotonic() - started) * 1000)
    if resp.status_code != 200:
        return {
            "ok": False,
            "status": resp.status_code,
            "detail": f"HTTP {resp.status_code}: {(resp.text or '').strip()[:180] or '(空响应体)'}",
            "duration_ms": duration_ms,
        }
    return {
        "ok": True,
        "duration_ms": duration_ms,
        "bytes": len(resp.content),
        "mime": "audio/mpeg",
        "audio": base64.b64encode(resp.content).decode(),
    }

# 匿名可访问的 GET 路径。末尾 `*` = 路径前缀，其余 = 精确路径。
# **白名单纪律**：新增公开 GET 必须在这里显式加一行并写明消费方，同时在
# test-units/test_vedal_auth.py 的白名单断言里加同一条。悄悄多一条公开 GET
# 就是悄悄扩大公网暴露面——不要靠"反正没人用"来推断。
PUBLIC_GET_PATHS: tuple[str, ...] = (
    # —— dashboard / 画面页静态壳（无秘密；数据接口都在 /manage/*） ——
    "/",  # dashboard SPA 入口
    "/index.html",  # 同上的显式入口
    "/assets/*",  # Vite 构建的哈希资源（dashboard + 三个 ui 入口的 JS/CSS）
    "/favicon.ico",
    "/banner.jpeg",  # client 观看页离线面板背景
    "/avatar.webp",  # client 观看页频道头像（TwitchChannelInfo）
    "/fonts/*",  # 合成器 / neuro 窗口 / client 的字体（各自 loadFonts）
    "/twitch/*",  # client 观看页 Twitch 图标与订阅 badge
    "/ui/*",  # 合成器 /ui/stream/、neuro 窗口 /ui/neuro/、聊天页 /ui/chat/
    # —— 匿名状态针眼 ——
    "/public/modules_status",  # 只暴露模块名 -> bool；见该端点注释
    "/public/stream_view",  # 观看页字段投影（live/标题/观众数…）；替代全量 /stream/status 公开
    "/public/setup_state",  # 消费方 = dashboard 启动判定：{initialized, key: active|expired}，永不回显 key 值
    # —— client 观看页（公网观众 + OBS 直载） ——
    "/manage/stream/view/*",  # 观看页 HTML 及其相对资源
    "/manage/stream/queue/messages",  # 观看页聊天增量补齐（弹幕内容=广播数据本身，与 /ui/events snapshot.chat 同源同性质）
    # —— 合成器（OBS / 观看页 iframe 的画面平面） ——
    "/manage/stream/ui/events",  # 合成器 SSE
    "/manage/stream/ui/manifest",  # 合成器渲染数据（场景/元素）
    "/manage/stream/ui/assets/*",  # 合成器素材（背景/立绘/no_source/上传图）
    "/manage/stream/emotes",  # 表情索引（chat 层 / client 聊天栏）
    "/manage/stream/emotes/images/*",  # 表情图片
    # —— neuro 窗口（被合成器 iframe 捕获，也可单独打开） ——
    "/manage/neuro_sama/ui/manifest",  # 窗口渲染数据（场景/元素）
    "/manage/neuro_sama/ui/assets/*",  # 窗口素材（立绘/高亮图）
    "/manage/neuro_sama/ui/media/*",  # 开场视频（后端要探测时长，文件归 ui/media）
    "/manage/neuro_sama/chat/events",  # 内容总线（含音频；音频 = 广播内容本身）
    "/manage/neuro_sama/state/events",  # 状态总线（场景/字幕/层显隐）
)

# 失败限流桶：{ip: (tokens, updated_monotonic)}。
# **重启清零可接受**：这是防在线爆破的软防线，不是持久审计；进程重启后攻击者
# 最多重新获得一个窗口，代价可忽略。
_login_buckets: dict[str, tuple[float, float]] = {}

# FastAPI 自带的文档/OpenAPI 路由不是 SPA 页面：启用鉴权时一并锁内
# （`/openapi.json` 是整个 API 面的侦察地图）。
_NON_SPA_GET_PATHS = frozenset(
    {"/openapi.json", "/docs", "/redoc", "/docs/oauth2-redirect"}
)


def _local_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _configured_auth_key() -> str:
    """当前生效的 auth_key（`--auth-key` 覆盖 config）；未启用返回 ""。"""
    cfg = _current_config()
    if cfg is None:
        return ""
    try:
        return effective_auth_key(cfg)
    except (TypeError, ValueError):
        return ""


def _is_public_path(method: str, path: str) -> bool:
    """匿名可访问判定（默认全保护，公开必须显式）。

    `/manage/*` 与 `/health` 之外是 dashboard SPA / 静态壳 / 公开针眼——它们没有
    秘密，且必须匿名可载入，登录遮罩才有机会出现（否则连输入 key 的页面都进不去）。
    `/health` 例外：payload 含各模块 url，属侦察面，移入锁内。
    """
    if path == "/login":
        return True
    if method != "GET":
        return False
    if (
        path != "/health"
        and path not in _NON_SPA_GET_PATHS
        and not (path == "/manage" or path.startswith("/manage/"))
    ):
        return True
    for entry in PUBLIC_GET_PATHS:
        if entry.endswith("*"):
            if path.startswith(entry[:-1]):
                return True
        elif path == entry or path == f"{entry}/":
            return True
    return False


def _client_ip(request: Request) -> str:
    """来源 IP：X-Forwarded-For 第一段（前置反代写入），否则 TCP peer。"""
    forwarded = request.headers.get("x-forwarded-for", "")
    first = forwarded.split(",", 1)[0].strip()
    if first:
        return first
    client = request.client
    return client.host if client and client.host else "unknown"


def _login_attempt_allowed(ip: str) -> bool:
    """按 IP 的令牌桶：返回 False = 已超限（本次失败不再计数）。"""
    now = time.monotonic()
    tokens, updated = _login_buckets.get(ip, (float(LOGIN_RATE_LIMIT), now))
    tokens = min(
        float(LOGIN_RATE_LIMIT),
        tokens + max(0.0, now - updated) * _LOGIN_RATE_PER_S,
    )
    if tokens < 1.0:
        _login_buckets[ip] = (tokens, now)
        return False
    _login_buckets[ip] = (tokens - 1.0, now)
    return True


def _reset_login_rate_limits() -> None:
    """清空限流桶（测试用；生产不需要）。"""
    _login_buckets.clear()


def _forwarded_https(request: Request) -> bool:
    """前置 nginx 终结 TLS：X-Forwarded-Proto 首段是 https 时 cookie 加 Secure。"""
    proto = request.headers.get("x-forwarded-proto", "")
    return proto.split(",", 1)[0].strip().lower() == "https"


def _bearer_token(request: Request) -> str:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    return token.strip() if scheme.lower() == "bearer" else ""


def _secret_equal(given: str, expected: str) -> bool:
    """`compare_digest` 的 str 版本只接受 ASCII；key 是无格式约束的不透明字符串，
    先按 UTF-8 编成 bytes，避免非 ASCII 口令直接 500。"""
    return secrets.compare_digest(given.encode("utf-8"), expected.encode("utf-8"))


def _credential_ok(request: Request, key: str) -> bool:
    """Bearer 或会话 cookie 任一匹配即可（两者都是不透明 key）。"""
    bearer = _bearer_token(request)
    if bearer and _secret_equal(bearer, key):
        return True
    cookie = request.cookies.get(AUTH_COOKIE, "")
    return bool(cookie) and _secret_equal(cookie, key)


def _unauthorized(detail: str = "unauthorized", status_code: int = 401) -> JSONResponse:
    return JSONResponse({"detail": detail}, status_code=status_code)


async def _fetch_module_state(
    name: str,
    *,
    want: Optional[str],
    drop: Optional[str],
) -> dict[str, Any]:
    """读取一个模块的 `/status` 投影，**原样**放进聚合结果。

    规则：只加观测字段（url/reachable/observed_at/elapsed_ms/error），不改名、
    不摊平、不合并模块返回的任何内容；任何失败都必须降级成本模块
    `reachable=false + error`，绝不让整次 `/manage/state` 变成 500。
    """
    url = module_url(name)
    observed_at = _local_iso()
    started = time.monotonic()
    entry: dict[str, Any] = {
        "url": url,
        "reachable": False,
        "observed_at": observed_at,
        "elapsed_ms": 0,
        "status": None,
        "error": None,
    }
    if not url:
        entry["error"] = "no url configured"
        return entry

    params: dict[str, str] = {}
    if want is not None:
        params["want"] = want
    if drop is not None:
        params["drop"] = drop

    path = _MODULE_STATUS_PATHS.get(name, "/status")
    try:
        async with httpx.AsyncClient(timeout=STATE_TIMEOUT_S) as client:
            response = await client.get(f"{url}{path}", params=params or None)
        if response.status_code != 200:
            raise RuntimeError(f"HTTP {response.status_code}: {response.text[:200]}")
        entry["status"] = response.json()
        entry["reachable"] = True
    except Exception as e:  # 连接/超时/非 200/坏 JSON 一律降级该模块
        entry["error"] = f"{type(e).__name__}: {e}"
    finally:
        # 观测完成时刻：freshness 描述的是"这份快照多久前拿到"，不是发出请求的时刻
        entry["observed_at"] = _local_iso()
        entry["elapsed_ms"] = max(0, int((time.monotonic() - started) * 1000))
    return entry


class SPAStaticFiles(StaticFiles):
    """SPA 回退：无扩展名的未命中路径返回 index.html（vue-router history 模式）。"""

    async def get_response(self, path: str, scope):
        try:
            return await super().get_response(path, scope)
        except StarletteHTTPException as e:
            if e.status_code == 404 and "." not in path.rsplit("/", 1)[-1]:
                return await super().get_response("index.html", scope)
            raise


def _dashboard_dir() -> Optional[Path]:
    # wheel 安装：包内 neuro_simulator/dashboard/（hatchling force-include）
    pkg = Path(__file__).parent.parent / "dashboard"
    if (pkg / "index.html").is_file():
        return pkg
    # editable 安装：仓库根 dashboard/dist
    repo = Path(__file__).parents[3] / "dashboard" / "dist"
    if (repo / "index.html").is_file():
        return repo
    return None


async def _reload_module(name: str) -> dict[str, Any]:
    """向单个模块发送 reload（vedal 自身 = 重读配置）。"""
    if name == "vedal":
        cfg = get_config()
        cfg.reload()
        log_kit.apply_levels(log_kit.resolve_level(cfg.module("vedal")))
        return {"status": "ok"}
    url = module_url(name)
    if not url:
        return {"status": "skipped", "detail": "module has no host/port or external_url"}
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.post(f"{url}/manage/reload")
        if r.status_code == 200:
            return {"status": "ok"}
        return {"status": "error", "detail": f"HTTP {r.status_code}: {r.text[:200]}"}
    except httpx.HTTPError as e:
        return {"status": "error", "detail": f"{type(e).__name__}: {e}"}


async def _reload_modules(names: set[str]) -> dict[str, Any]:
    return {name: await _reload_module(name) for name in sorted(names)}


def create_app() -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        print(f"[vedal] ready: dashboard_dir={_dashboard_dir()} modules={_module_names()}", flush=True)
        # 仅 INIT 模式生成一次性安装密钥；disabled/enabled（含 --skip-init-gate /
        # --auth-key 的合成态）不生成、不打印。进程重启 = 新一轮安装。
        if _auth_mode() == AUTH_MODE_UNINITIALIZED:
            _generate_setup_key()
        yield

    app = FastAPI(title="vedal", lifespan=lifespan)

    # ---------- 单 key 认证中间件（路由之前；静态托管也在保护范围内） ----------
    #
    # 默认全保护，公开路径由 `_is_public_path` 的显式清单决定。已初始化且 key 为空 =
    # 整条中间件短路成 `call_next`，与未引入鉴权时的行为逐字一致。
    #
    # INIT 模式（键缺失）是独立分支：不存在可比对的 key，管理面（含 /login）一律
    # 401；只有 `/setup/*`（路由自校验）、`/public/setup_state` 与静态/画面白名单
    # 放行。`/setup/*` 在**所有模式**下都放行到路由层——非 INIT 时路由自己返回 410，
    # 避免在受保护端点上复制第二套鉴权分支。
    #
    # 已建立的 SSE 连接**不在每个事件上重新校验**：key 轮换后旧连接可继续，
    # 直到客户端重新建连（文档已写明这一延迟）。

    @app.middleware("http")
    async def auth_middleware(request: Request, call_next):
        path = request.url.path
        mode = _auth_mode()
        if mode == AUTH_MODE_UNINITIALIZED:
            if path == "/public/setup_state" or path == "/setup" or path.startswith("/setup/"):
                return await call_next(request)
            # /login 也在 401 之列：此时没有管理 key 可比。
            if path != "/login" and _is_public_path(request.method, path):
                return await call_next(request)
            return _unauthorized()
        # 已初始化：/setup/* 仍放行到路由（它们自己 410，见上）。
        if _current_config() is not None and (path == "/setup" or path.startswith("/setup/")):
            return await call_next(request)
        key = _configured_auth_key()
        if not key or _is_public_path(request.method, path):
            return await call_next(request)
        if _credential_ok(request, key):
            return await call_next(request)
        # Bearer 错 key 也要计入来源 IP 的爆破限流；没有凭证的 401 不计数
        # （否则一个只读探测就能把合法用户的桶耗光）。
        if _bearer_token(request) and not _login_attempt_allowed(_client_ip(request)):
            return _unauthorized("too many failed attempts", 429)
        return _unauthorized()

    # ---------- 健康检查（锁内：payload 含各模块 url） ----------

    @app.get("/health")
    async def health():
        modules: dict[str, Any] = {}
        for name in _module_names():
            if name == "vedal":
                # 自身不发起 HTTP 探测（会递归），能响应即视为可达
                modules["vedal"] = {"url": module_url("vedal"), "reachable": True}
                continue
            url = module_url(name)
            modules[name] = {"url": url, "reachable": await _is_reachable(url)}
        return {"status": "ok", "module": "vedal", "modules": modules}

    # ---------- 单 key 认证：登录 / 登出 / 匿名状态针眼 ----------

    @app.post("/login")
    async def login(request: Request):
        """用 key 换一个会话 cookie（浏览器所有请求含 EventSource 都会自动携带）。

        - 鉴权未启用（auth_key 为空）：公开端点，但没有可换的东西，直接 ok 不设 cookie；
        - 错 key：按来源 IP 令牌桶限流，超限 429，否则 401；
        - 正确 key：Set-Cookie ns_auth=...；X-Forwarded-Proto=https 时加 Secure。
        """
        try:
            payload = await request.json()
        except ValueError:
            payload = None
        submitted = payload.get("key") if isinstance(payload, dict) else None
        submitted = submitted if isinstance(submitted, str) else ""
        key = _configured_auth_key()
        if not key:
            return {"status": "ok"}
        if not _secret_equal(submitted, key):
            if not _login_attempt_allowed(_client_ip(request)):
                raise HTTPException(status_code=429, detail="too many failed attempts")
            raise HTTPException(status_code=401, detail="unauthorized")
        response = JSONResponse({"status": "ok"})
        response.set_cookie(
            AUTH_COOKIE,
            key,
            max_age=AUTH_COOKIE_MAX_AGE,
            httponly=True,
            samesite="Lax",
            secure=_forwarded_https(request),
            path="/",
        )
        return response

    @app.post("/logout")
    async def logout():
        """清除会话 cookie（此端点走保护规则：必须已认证，不特判公开）。"""
        response = JSONResponse({"status": "ok"})
        response.delete_cookie(AUTH_COOKIE, path="/")
        return response

    @app.get("/public/modules_status")
    async def public_modules_status():
        """匿名模块存活针眼：只有 `name -> bool`，**没有 url/pid/managed/error**。

        复用 `/manage/modules` 的同一套可达性判定（`_module_reachable`），不新增
        探测实现。匿名观众 / OBS 只需要知道"模块是否在跑"，不需要看到内网地址、
        PID 或错误文本——那些是侦察面。端点存在本身也兼作 vedal 的匿名存活探针
        （`/health` 已移入锁内）。
        """
        return {
            "modules": {name: await _module_reachable(name) for name in _module_names()}
        }

    @app.get("/public/stream_view")
    async def public_stream_view():
        """匿名观看页针眼：只投影观众页真正消费的几个字段。

        全量 `/stream/status`（loop.last_error、neuro_link.url、conversation_id、
        chatbot 配置……）属锁内的管理数据；WatchView 实际只用"是否在播、标题/分区/
        标签、观众数、本场是否存在、开始时刻"。复用同一套扇出
        （`_fetch_module_state`，want 做分区过滤），摊平后只放行这些字段；
        stream 不可达时返回 offline 形状——永不 5xx、永不回显错误文本
        （audience.error 在这里恒为 null）。字段形状由契约测试钉住。
        """
        entry = await _fetch_module_state("stream", want="loop,metadata,audience", drop=None)
        sections = (entry.get("status") or {}).get("sections") or {}
        loop = (sections.get("loop") or {}).get("current") or {}
        meta = (sections.get("metadata") or {}).get("current") or {}
        aud = (sections.get("audience") or {}).get("current") or {}
        persisted = loop.get("persisted")
        persisted = persisted if isinstance(persisted, dict) else {}
        return {
            "state": loop.get("state") or "offline",
            "live": bool(meta.get("live")),
            "title": meta.get("title"),
            "category": meta.get("category"),
            "tags": meta.get("tags") or [],
            "has_session": bool(loop.get("session_id")),
            "started_at": (
                persisted.get("started_at") if persisted.get("state") != "offline" else None
            ),
            "audience": {
                "viewers": aud.get("viewers"),
                "viewers_source": aud.get("viewers_source"),
                "updated_at": aud.get("updated_at"),
                "error": None,
            },
        }

    # ---------- 首次运行初始化（setup wizard） ----------
    #
    # 中间件对所有模式下的 `/setup/*` 放行，鉴权由这里自校验（“一条路径一个语义”）：
    # INIT 模式外统一 410；INIT 内先校验安装密钥会话。安装密钥只存在内存，
    # setup_state 只报告 active/expired，**永不回显 key 值**。

    @app.get("/public/setup_state")
    async def public_setup_state():
        """dashboard 启动判定针眼（匿名）：`{initialized, key}`。

        - 已初始化（disabled / enabled / --skip-init-gate 合成态）→ `{initialized: true}`；
        - INIT 模式 → `{initialized: false, key: "active"|"expired"}`；
        - 永不返回安装密钥本身，也不返回持有者/到期时刻。
        """
        if _auth_mode() != AUTH_MODE_UNINITIALIZED:
            return {"initialized": True}
        return {
            "initialized": False,
            "key": "active" if _setup_key_active() else "expired",
        }

    @app.post("/setup/verify")
    async def setup_verify(request: Request):
        """安装密钥验证与心跳（同端点，前端每 ~30s 发一次）。

        key 正确：首次认领 / 同 IP 续期 / 不同 IP 接管（旧 holder 下一拍 410）。
        key 错误：401，计入与 /login 同一个按 IP 令牌桶；不改 holder、不续期。
        会话到期：410 并销毁（不自动再生，恢复 = 重启 vedal 或 --skip-init-gate）。
        """
        if _auth_mode() != AUTH_MODE_UNINITIALIZED:
            return _setup_error(410, SETUP_GONE_DETAIL)
        try:
            payload = await request.json()
        except ValueError:
            payload = None
        status, detail = _setup_verify_ip(
            request, _setup_submitted_key(request, payload)
        )
        if status != 200:
            return _setup_error(status, detail)
        return {"status": "ok"}

    @app.get("/setup/config")
    async def setup_config(request: Request):
        """设置向导读取全量配置：payload 与 GET /manage/config 完全一致。

        只对安装密钥当前持有者的 IP 开放；api_key 明文回显沿用 Services 卡先例
        （操作员就是控制台持有者）。
        """
        if _auth_mode() != AUTH_MODE_UNINITIALIZED:
            return _setup_error(410, SETUP_GONE_DETAIL)
        error = _setup_session_error(request)
        if error is not None:
            return _setup_error(*error)
        cfg = get_config()
        return {"config": cfg.data, "usage": service_usage(cfg.data)}

    @app.post("/setup/tts-test")
    async def setup_tts_test(request: Request):
        """向导内的 TTS 试听：会话校验后转调 /manage/tts/test 的同一实现。"""
        if _auth_mode() != AUTH_MODE_UNINITIALIZED:
            return _setup_error(410, SETUP_GONE_DETAIL)
        payload = await request.json()
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="body 必须是 JSON 对象")
        error = _setup_session_error(request, payload)
        if error is not None:
            return _setup_error(*error)
        return await _run_tts_test(
            str(payload.get("region") or ""), str(payload.get("key") or "")
        )

    @app.post("/setup/llm-test")
    async def setup_llm_test(request: Request):
        """向导内的 LLM 连通性测试：会话校验后转调 /manage/llm-test 的同一实现。"""
        if _auth_mode() != AUTH_MODE_UNINITIALIZED:
            return _setup_error(410, SETUP_GONE_DETAIL)
        payload = await request.json()
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="body 必须是 JSON 对象")
        error = _setup_session_error(request, payload)
        if error is not None:
            return _setup_error(*error)
        return await _run_llm_test(payload)

    @app.post("/setup/commit")
    async def setup_commit(request: Request):
        """一次性提交向导配置：校验 -> 原子写盘 -> 销毁安装密钥 -> vedal reload。

        - 校验失败 400，磁盘不动；
        - 成功后安装密钥立即销毁，所有 `/setup/*` 转 410；
        - 不向模块扇出 reload：此时模块本来就没在跑（INIT 模式下 module_run 是 409）。
        """
        cfg = get_config()
        if _auth_mode() != AUTH_MODE_UNINITIALIZED:
            return _setup_error(410, SETUP_GONE_DETAIL)
        try:
            payload = await request.json()
        except ValueError:
            raise HTTPException(status_code=400, detail="body 必须是 JSON 对象")
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="body 必须是 JSON 对象")
        error = _setup_session_error(request, payload)
        if error is not None:
            return _setup_error(*error)
        new_config = payload.get("config")
        if not isinstance(new_config, dict):
            raise HTTPException(status_code=400, detail='body 必须是 {"config": {...}}')
        try:
            validate_config(new_config)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        _persist_config(cfg, new_config)
        _destroy_setup_key()
        cfg.reload()
        print(f"[vedal] setup completed; config written to {cfg.WORKDIR / CONFIG_FILENAME}", flush=True)
        return {"status": "ok"}

    # ---------- /manage/state：各模块状态机投影的全景聚合 ----------
    # 必须注册在通用代理 /manage/{module}/{path} 之前；根路径 `/state` 属于 dashboard
    # 的 State 页（spa 回退），API 挤在根上会把那个页面遮蔽掉（2026-10-24 实机踩过）。

    @app.get("/manage/state")
    async def state(
        want: Optional[str] = None,
        drop: Optional[str] = None,
        modules: Optional[str] = None,
    ):
        """并发读取各模块 `/status`，原样聚合；**不做二次计算/缓存/摊平**。

        - `want`/`drop` 原样透传给每个模块（分区级过滤由模块解释）；
        - `modules=stream,neuro_sama` 只聚合指定模块（默认 config 里的全部模块）；
        - vedal 自身没有状态机投影，不进 `modules`；
        - `/manage/modules` 的生命周期信息（managed/pid）是另一条路径的语义，不混进来；
        - 任何模块失败只影响它自己：`reachable=false + error`，HTTP 永远 200。
        """
        names = [name for name in _module_names() if name != "vedal"]
        if modules:
            requested = {part.strip() for part in modules.split(",") if part.strip()}
            names = [name for name in names if name in requested]

        results = await asyncio.gather(
            *(_fetch_module_state(name, want=want, drop=drop) for name in names),
            return_exceptions=True,
        )

        payload: dict[str, Any] = {}
        for name, result in zip(names, results):
            if isinstance(result, BaseException):
                # _fetch 自己已经兜底过；这里是防御性分支（例如取消/意外异常）
                payload[name] = {
                    "url": module_url(name),
                    "reachable": False,
                    "observed_at": _local_iso(),
                    "elapsed_ms": 0,
                    "status": None,
                    "error": f"{type(result).__name__}: {result}",
                }
            else:
                payload[name] = result
        return {"vedal": {"module": "vedal", "ts": _local_iso()}, "modules": payload}

    # ---------- /manage：全局配置管理 ----------

    @app.get("/manage/config")
    async def manage_get_config():
        """结构化配置 + 服务反查表（每个服务 id 被哪些配置字段引用）。"""
        cfg = get_config()
        return {"config": cfg.data, "usage": service_usage(cfg.data)}

    @app.put("/manage/config")
    async def manage_save_config(request: Request):
        """保存结构化配置：悬空引用自动清空 -> 校验 -> 写盘 -> 按变动 schema 热重载。

        删除服务导致的引用悬空在此处兜底清理（dashboard 已在删除时先行确认并
        清空，这里防手动编辑/并发覆盖）；返回 cleared_references 供前端提示。
        """
        payload = await request.json()
        new_config = payload.get("config")
        if not isinstance(new_config, dict):
            raise HTTPException(status_code=400, detail="body 必须是 {\"config\": {...}}")

        cleared = sweep_dangling_refs(new_config)
        try:
            validate_config(new_config)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

        cfg = get_config()
        old_schemas = cfg.data
        changed = [
            name
            for name in list(old_schemas) + [n for n in new_config if n not in old_schemas]
            if old_schemas.get(name) != new_config.get(name)
        ]
        if changed:
            _persist_config(cfg, new_config)
            # 文件已是新真源：无条件刷新 vedal 自身内存配置（此前仅改模块 schema 时
            # vedal 不刷新，导致代理 module_url 打旧地址、GET /manage/config 返回旧内容）
            cfg.reload()

        # server 是全局共用 schema（服务注册表在此）：变动时影响所有引用它的模块
        targets: set[str] = set()
        for name in changed:
            if name == SERVER_SCHEMA:
                # 仅重载当前可达的模块（未运行的模块跳过，避免 ConnectError）
                for m in _module_names():
                    url = module_url(m)
                    if url and await _is_reachable(url):
                        targets.add(m)
                targets.add("vedal")
            else:
                targets.add(name)
        if "vedal" in changed:
            targets.add("vedal")

        reloads = await _reload_modules(targets) if changed else {}
        print(f"[vedal] config saved: changed={changed} cleared={cleared} reloads={reloads}", flush=True)
        return {
            "status": "ok",
            "changed_schemas": changed,
            "reloads": reloads,
            "cleared_references": cleared,
        }

    @app.post("/manage/config/reload-all")
    async def manage_reload_all():
        """向所有**可达**的模块和 vedal 自身执行 reload。"""
        targets = {"vedal"}
        for m in _module_names():
            url = module_url(m)
            if url and await _is_reachable(url):
                targets.add(m)
        reloads = await _reload_modules(targets)
        print(f"[vedal] reload-all: {reloads}", flush=True)
        return {"status": "ok", "reloads": reloads}

    # ---------- TTS 服务凭据自检 ----------

    @app.post("/manage/tts/test")
    async def manage_tts_test(request: Request):
        """用传入的 azure 凭据合成一句固定话术，验证 region/key（不读不写配置）。

        直接打 Azure Speech 官方 REST API：无 SDK 依赖、不要求 neuro 模块在跑；
        文本固定在服务端——这是凭据自检，不是自由合成端点。音色/音高与
        neuro_sama/tts.py 的实配一致（en-US-AshleyNeural ×1.25），试听即真实效果。
        region 严格校验格式：它会被拼进 host（`{region}.tts.speech.microsoft.com`），
        含 `.`/`/`/`@` 的值可以劫持目标主机，正则白名单是唯一正确挡法。
        """
        payload = await request.json()
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="body 必须是 JSON 对象")
        return await _run_tts_test(
            str(payload.get("region") or ""), str(payload.get("key") or "")
        )

    @app.post("/manage/llm-test")
    async def manage_llm_test(request: Request):
        """用传入的表单值打一次 OpenAI 风格请求，验证 LLM 连通性（不读写配置）。

        与 setup 向导共用 `_run_llm_test`；base_url 允许 loopback（本地 ollama
        是正当用例——这是操作员专属面，不是不经意的后台抓取）。响应/日志不回显
        api_key；HTTP 恒 200（自检失败不是 vedal 的失败）。
        """
        payload = await request.json()
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="body 必须是 JSON 对象")
        return await _run_llm_test(payload)

    # ---------- /manage：模块生命周期 + 状态 ----------
    # 注意：必须注册在通用代理 /manage/{module}/{path:path} 之前

    @app.get("/manage/modules")
    async def manage_modules_status():
        modules: dict[str, Any] = {}
        for name in _module_names():
            url = module_url(name)
            reachable = await _module_reachable(name)
            entry = _managed.get(name)
            managed = entry is not None and entry.proc.poll() is None
            pid = entry.proc.pid if managed else _live_pid(name)
            modules[name] = {
                "url": url,
                "reachable": reachable,
                "managed": managed,
                "pid": pid,
            }
        return {"modules": modules}

    @app.post("/manage/module_run/{module_name}")
    async def manage_module_run(module_name: str):
        """以子进程方式启动模块（入口约定 neuro_simulator.<module>.main）。"""
        if module_name == "vedal":
            raise HTTPException(status_code=400, detail="vedal 是管理进程本身，请用其独立入口启动")
        if init_gate_blocks(get_config()):
            raise HTTPException(
                status_code=409,
                detail="vedal 尚未初始化：请先在设置向导（/setup）完成配置，或用 --skip-init-gate 启动 vedal 旁路",
            )
        if module_name == SERVER_SCHEMA or module_name not in get_config().data:
            raise HTTPException(status_code=404, detail=f"unknown module: {module_name}")
        if not _module_entry_available(module_name):
            raise HTTPException(
                status_code=400,
                detail=f"module {module_name} 没有可运行的入口（neuro_simulator.{module_name}.main 不存在）",
            )
        return await _run_module(module_name)

    @app.post("/manage/module_stop/{module_name}")
    async def manage_module_stop(module_name: str):
        """停止模块（托管进程直接发信号；其它实例经 PID 文件定位）。"""
        if module_name == "vedal":
            raise HTTPException(status_code=400, detail="vedal 是管理进程本身，请直接停止其入口进程")
        if module_name == SERVER_SCHEMA or module_name not in get_config().data:
            raise HTTPException(status_code=404, detail=f"unknown module: {module_name}")
        return await _stop_module(module_name)

    @app.post("/manage/module_restart/{module_name}")
    async def manage_module_restart(module_name: str):
        """重启模块：先停止（若由 vedal 托管）再启动。"""
        if module_name == "vedal":
            raise HTTPException(status_code=400, detail="vedal 是管理进程本身，请直接重启其入口进程")
        if module_name == SERVER_SCHEMA or module_name not in get_config().data:
            raise HTTPException(status_code=404, detail=f"unknown module: {module_name}")
        if not _module_entry_available(module_name):
            raise HTTPException(
                status_code=400,
                detail=f"module {module_name} 没有可运行的入口（neuro_simulator.{module_name}.main 不存在）",
            )
        await _stop_module(module_name)  # 运行中则停止（托管或 PID 文件定位）；未运行则无操作
        return await _run_module(module_name)

    # ---------- /manage/<module>/...：模块请求代理（完整路径转发 + SSE 流式透传） ----------

    # ---------- 进程日志 ----------
    #
    # 两条路径、两个语义（与"读状态"那套 /status vs /state/events 的分工同构）：
    # - `/manage/vedal/logs[/events]`   vedal **自己**的内存（活体；路径形状与其它模块
    #   经代理的 `/manage/<module>/logs` 一致，前端一套 URL 模式吃三个模块）
    # - `/manage/logs/<module>`         磁盘文件（vedal 读，进程死了仍可读）
    # 模块活着时前端走内存；探测到不可达就回落到磁盘端点，并明确告诉用户
    # "这不是实时输出，是那个进程最后留下的记录"。

    @app.get("/manage/vedal/logs")
    async def own_logs(max_bytes: int = log_kit.TAIL_MAX_BYTES):
        """vedal 自己的输出尾部（内存环形缓冲，只含本次运行）。"""
        log = log_kit.current("vedal")
        if log is None:
            raise HTTPException(status_code=503, detail="日志未启用：vedal 不是经 main() 启动的")
        return log.snapshot(log_kit.clamp_bytes(log, max_bytes))

    @app.get("/manage/vedal/logs/events")
    async def own_logs_events(since: int = -1, max_bytes: int = log_kit.TAIL_MAX_BYTES):
        """vedal 自己日志的 SSE 跟随。"""
        log = log_kit.current("vedal")
        if log is None:
            raise HTTPException(status_code=503, detail="日志未启用：vedal 不是经 main() 启动的")
        return StreamingResponse(
            log_kit.sse_stream(
                log, since=since, max_bytes=log_kit.clamp_bytes(log, max_bytes)
            ),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/manage/logs/{module_name}")
    async def module_logs_from_disk(module_name: str, max_bytes: int = log_kit.TAIL_MAX_BYTES):
        """某模块磁盘日志的尾部（进程不在了才需要它，故它读文件而不是转发请求）。

        只读**当前**那个文件（`.log`）；更早的内容在 `.log.1`/`.log.2`，响应里的
        `disk.files` 会列出它们，前端据此说明"总共还有多少可翻"。
        """
        cfg = get_config()
        if module_name not in cfg.data:
            raise HTTPException(status_code=404, detail=f"unknown module: {module_name}")
        info = log_kit.read_disk_tail(
            cfg.WORKDIR, module_name, max_bytes=max(1, min(int(max_bytes), DISK_READ_MAX_BYTES))
        )
        # 只报"有没有活着的进程"（读 PID 文件），不报 URL/可达性：那个的权威是
        # /manage/modules，前端已经有它，这里抄第二份就会有两个真相。
        info["pid"] = _live_pid(module_name)
        info["running"] = info["pid"] is not None
        return info

    @app.api_route("/manage/{module}/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
    async def proxy_module(module: str, path: str, request: Request):
        if module == SERVER_SCHEMA:
            raise HTTPException(status_code=400, detail=f"{SERVER_SCHEMA} 是全局 schema，不是可代理的模块")
        if module not in get_config().data:
            raise HTTPException(status_code=404, detail=f"unknown module: {module}")
        url = module_url(module)
        if not url:
            raise HTTPException(status_code=503, detail=f"module {module} 未配置 host/port 或 external_url")

        body = await request.body()
        # 媒体元素（开场视频）会发 Range 请求做 seek/断点加载；代理必须原样带上，
        # 并保留上游的 206 / Content-Range 等响应头，否则浏览器只能拿到一个
        # 被缓冲的 200 全量响应，视频会从头加载、拖动/中途接续失效。
        forward_headers = {"Content-Type": request.headers.get("content-type", "application/json")}
        for name in ("range", "if-range", "if-none-match", "if-modified-since"):
            value = request.headers.get(name)
            if value:
                forward_headers[name] = value
        # read 超时置 None：SSE 长连接期间可能较长时间没有新数据
        client = httpx.AsyncClient(timeout=httpx.Timeout(60.0, read=None))
        try:
            req = client.build_request(
                request.method,
                f"{url}/{path}",
                params=dict(request.query_params),
                content=body,
                headers=forward_headers,
            )
            r = await client.send(req, stream=True)
        except httpx.HTTPError as e:
            await client.aclose()
            raise HTTPException(status_code=502, detail=f"module {module} 请求失败: {type(e).__name__}: {e}")

        ctype = r.headers.get("content-type", "")
        if "text/event-stream" in ctype:
            # 流式透传：client 的生命周期跟随响应流（流结束/客户端断开时清理）
            async def pipe():
                try:
                    async for chunk in r.aiter_bytes():
                        yield chunk
                except httpx.HTTPError:
                    # 上游（neuro/stream）中途掉线：客户端 EventSource 会自动重连，
                    # 这里静默结束，避免 uvicorn 把断管当成未处理异常刷 traceback。
                    return
                finally:
                    await r.aclose()
                    await client.aclose()

            return StreamingResponse(
                pipe(),
                status_code=r.status_code,
                media_type=ctype,
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )

        response_headers = {
            name: r.headers[name]
            for name in (
                "content-range",
                "accept-ranges",
                "content-length",
                "etag",
                "last-modified",
                "cache-control",
            )
            if name in r.headers
        }
        # 视频/音频/图片按块透传：媒体元素能边下边播，Range seek 也无需等整个
        # 文件缓冲完。其它响应保持原来的整体缓冲语义。
        if ctype.startswith(("video/", "audio/", "image/")):
            async def pipe_media():
                try:
                    async for chunk in r.aiter_bytes():
                        yield chunk
                finally:
                    await r.aclose()
                    await client.aclose()

            return StreamingResponse(
                pipe_media(),
                status_code=r.status_code,
                media_type=ctype,
                headers=response_headers,
            )

        try:
            content = await r.aread()
        except httpx.HTTPError as e:
            await r.aclose()
            await client.aclose()
            raise HTTPException(status_code=502, detail=f"module {module} 请求失败: {type(e).__name__}: {e}")
        await r.aclose()
        await client.aclose()
        return Response(
            content=content,
            status_code=r.status_code,
            media_type=ctype,
            headers=response_headers,
        )

    # ---------- dashboard 静态托管（放在最后，避免遮挡 API 路由） ----------

    dash_dir = _dashboard_dir()
    if dash_dir:
        app.mount("/", SPAStaticFiles(directory=dash_dir, html=True), name="dashboard")
    else:
        @app.get("/")
        async def _no_dashboard():
            return {"detail": "dashboard dist 未找到：请在 dashboard/ 下运行 npm run build"}

    return app


app = create_app()

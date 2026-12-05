"""neuro_simulator 共享配置管理（独立于任何单一模块，供所有模块复用）。

config.json 结构（按模块分 schema + 全局服务注册表）：
    server:                          # 全局共用
      llm_services: {<id>: {...}}    # LLM 服务注册表（id 即引用键）
      tts_services: {<id>: {...}}    # TTS 服务注册表
    neuro_sama: { ..., model: <llm_id>, tts: <tts_id|"null"|""> }
    vedal:    {...}
    stream:   { ..., chatbot: { ..., model: <llm_id> } }
    # 未来模块各自新增顶层 schema，照此惯例引用服务

服务引用语义：
- llm 引用（neuro_sama.model / stream.chatbot.model）：非空时必须是
  llm_services 中已定义的 id；未配置/悬空 → 相关功能明确报错或跳过。
- tts 引用（neuro_sama.tts）："null"=内置虚拟 TTS（无音频、估算时长驱动字幕）；
  ""=关闭；其余必须是 tts_services 中已定义的 id。

惯例：
- 工作目录默认 ~/.config/neuro-simulator，CLI --dir/-D 可覆盖，自动创建
- 配置文件为工作目录下的 config.json（JSON 格式，全程可经 dashboard 编辑）
- 包内携带 config.json.example，首次启动自动部署
- 热重载：Config.reload() 重读文件；validate_config() 供 vedal 保存时校验；
  sweep_dangling_refs() 实现"删除服务时自动清空引用它的地方"

监听地址 host/port 仅认配置文件（无 CLI 覆盖）；运行期修改需重启进程。
例外：`--auth-key` / `--skip-init-gate` 是启动门/首次运行流程的护栏 flag，
由各入口在 main() 解析后写入模块级运行时状态（见 `effective_auth_mode`）。

vedal 鉴权三态（判据 = config `vedal.auth_key` 键**是否存在**，不是值是否为空）：
- 键缺失            -> uninitialized（未初始化：只跑 vedal，管理面对所有人锁，进 setup 向导）
- 键存在且为 ""     -> disabled（已初始化、显式关闭鉴权；与旧版"空=不拦"逐字一致）
- 键存在且非空      -> enabled（已初始化、鉴权开启）
"""

import json
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .log_kit import LEVELS as LOG_LEVELS

DEFAULT_WORKDIR = os.path.expanduser("~/.config/neuro-simulator")
CONFIG_FILENAME = "config.json"
EXAMPLE_FILENAME = "config.json.example"
SERVER_SCHEMA = "server"

# 各模块的数据子目录：模块名 -> workdir 下的子目录名
MODULE_DATA_DIRS = {
    "neuro_sama": "neuro-sama",
    "stream": "stream",
}

# 服务引用字段清单：(schema, 点分路径, 服务种类)。新增引用只需加一行。
REF_LLM = "llm"
REF_TTS = "tts"
REF_FIELDS: List[Tuple[str, str, str]] = [
    ("neuro_sama", "model", REF_LLM),
    ("stream", "chatbot.model", REF_LLM),
    ("neuro_sama", "tts", REF_TTS),
]
TTS_BUILTIN_IDS = ("null",)  # 保留字：内置虚拟 TTS（""=关闭 另行处理）

TTS_TYPES = ("azure_tts",)

# vedal 鉴权三态（见模块 docstring）。判据是 auth_key 键是否存在。
AUTH_MODE_UNINITIALIZED = "uninitialized"
AUTH_MODE_DISABLED = "disabled"
AUTH_MODE_ENABLED = "enabled"

# 哨兵：区分"键缺失"与"键存在且为空串"（get("auth_key", "") 会把两者混为一谈）。
_AUTH_KEY_MISSING = object()


@dataclass(frozen=True)
class LLMService:
    id: str
    display_name: str
    base_url: str
    api_key: str
    model: str
    extra_body: Dict[str, Any] = field(default_factory=dict)
    timeout: float = 60.0


@dataclass(frozen=True)
class TTSService:
    id: str
    display_name: str
    type: str
    azure_region: str = ""
    azure_key: str = ""
    timeout: float = 10.0


def _as_int(ns: dict, key: str, default: int) -> int:
    value = ns.get(key, default)
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{key} 必须是整数（当前: {value!r}）")


def _as_float(ns: dict, key: str, default: float) -> float:
    value = ns.get(key, default)
    try:
        return float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{key} 必须是数字（当前: {value!r}）")


# ---------- 服务注册表读取 ----------


def _services_of(data: Dict[str, Any], kind: str) -> Dict[str, Any]:
    server = data.get(SERVER_SCHEMA)
    if not isinstance(server, dict):
        return {}
    key = "llm_services" if kind == REF_LLM else "tts_services"
    value = server.get(key)
    return value if isinstance(value, dict) else {}


def get_llm_service(data: Dict[str, Any], ref: str) -> Optional[LLMService]:
    """按 id 解析 LLM 服务；不存在/不完整返回 None。"""
    entry = _services_of(data, REF_LLM).get(ref)
    if not isinstance(entry, dict):
        return None
    return LLMService(
        id=ref,
        display_name=str(entry.get("display_name") or ref),
        base_url=str(entry.get("api_base_url") or "").strip(),
        api_key=str(entry.get("api_key") or ""),
        model=str(entry.get("api_model_name") or "").strip(),
        extra_body=dict(entry.get("api_extra_body") or {})
        if isinstance(entry.get("api_extra_body"), dict)
        else {},
        timeout=_opt_float(entry, "timeout", 60.0) or 60.0,
    )


def get_tts_service(data: Dict[str, Any], ref: str) -> Optional[TTSService]:
    entry = _services_of(data, REF_TTS).get(ref)
    if not isinstance(entry, dict):
        return None
    return TTSService(
        id=ref,
        display_name=str(entry.get("display_name") or ref),
        type=str(entry.get("type") or "azure_tts"),
        azure_region=str(entry.get("azure_tts_region") or ""),
        azure_key=str(entry.get("azure_tts_key") or ""),
        timeout=_opt_float(entry, "timeout", 10.0) or 10.0,
    )


def _opt_float(entry: dict, key: str, default: float) -> Optional[float]:
    value = entry.get(key, default)
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _get_path(obj: dict, dotted: str) -> Any:
    cur: Any = obj
    for part in dotted.split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(part)
    return cur


def _set_path(obj: dict, dotted: str, value: Any) -> None:
    parts = dotted.split(".")
    cur = obj
    for part in parts[:-1]:
        cur = cur.setdefault(part, {})
    cur[parts[-1]] = value


def service_usage(data: Dict[str, Any]) -> Dict[str, Dict[str, List[str]]]:
    """反查每个服务被哪些配置项使用：{kind: {service_id: [字段路径...]}}。

    供 vedal GET /manage/config 返回给 dashboard（删除前警告"谁在用"）。
    """
    usage: Dict[str, Dict[str, List[str]]] = {REF_LLM: {}, REF_TTS: {}}
    for schema, dotted, kind in REF_FIELDS:
        value = _get_path(data.get(schema) or {}, dotted)
        if isinstance(value, str) and value:
            usage[kind].setdefault(value, []).append(f"{schema}.{dotted}")
    return usage


def sweep_dangling_refs(data: Dict[str, Any]) -> List[str]:
    """把指向不存在服务的引用清空（"删除服务时自动清空调用处"）。

    原地修改并返回被清空的字段路径列表。tts 引用允许保留内置 "null"。
    """
    cleared: List[str] = []
    for schema, dotted, kind in REF_FIELDS:
        ns = data.get(schema)
        if not isinstance(ns, dict):
            continue
        value = _get_path(ns, dotted)
        if not isinstance(value, str) or not value:
            continue
        if kind == REF_TTS and value in TTS_BUILTIN_IDS:
            continue
        if value not in _services_of(data, kind):
            _set_path(ns, dotted, "")
            cleared.append(f"{schema}.{dotted}")
    return cleared


# ---------- vedal 鉴权三态 + 启动 flag（机制；策略在各模块） ----------
#
# 运行时 flag 由各入口 main() 解析后设置一次，是**进程级**状态。它们刻意覆盖
# config 判定，因为 key 可以热生效（改了立刻按新 key 校验），而监听地址不能热改
# ——这正是"CLI 不覆盖 host/port"先例的有意例外。
_runtime_auth_key: Optional[str] = None
_runtime_skip_init_gate = False


def set_runtime_auth_key(key: Optional[str]) -> None:
    """vedal `--auth-key`：非空时鉴权视为 enabled，且优先于 config 中的值。"""
    global _runtime_auth_key
    _runtime_auth_key = key or None


def set_runtime_skip_init_gate(skip: bool = True) -> None:
    """三个入口的 `--skip-init-gate`：本进程把"未初始化"视为已过闸。"""
    global _runtime_skip_init_gate
    _runtime_skip_init_gate = bool(skip)


def runtime_auth_key() -> Optional[str]:
    return _runtime_auth_key


def runtime_skip_init_gate() -> bool:
    return _runtime_skip_init_gate


def reset_runtime_flags() -> None:
    """清空运行时 flag（测试用；生产每个进程只解析一次 argv）。"""
    global _runtime_auth_key, _runtime_skip_init_gate
    _runtime_auth_key = None
    _runtime_skip_init_gate = False


def _config_data(cfg_or_data: Any) -> Dict[str, Any]:
    """接受 Config 实例或裸 dict（测试方便）。"""
    data = getattr(cfg_or_data, "data", cfg_or_data)
    return data if isinstance(data, dict) else {}


def _raw_auth_key(data: Dict[str, Any]) -> Any:
    ns = data.get("vedal")
    if not isinstance(ns, dict) or "auth_key" not in ns:
        return _AUTH_KEY_MISSING
    return ns["auth_key"]


def vedal_auth_mode(cfg_or_data: Any) -> str:
    """纯 config 判定的三态：uninitialized / disabled / enabled。

    键缺失 -> uninitialized；键存在且 "" -> disabled；键存在且非空 -> enabled。
    非字符串值（validate_config 本应拒绝）按未初始化处理（fail closed）。
    """
    value = _raw_auth_key(_config_data(cfg_or_data))
    if value is _AUTH_KEY_MISSING or not isinstance(value, str):
        return AUTH_MODE_UNINITIALIZED
    return AUTH_MODE_ENABLED if value else AUTH_MODE_DISABLED


def effective_auth_mode(cfg_or_data: Any) -> str:
    """叠加运行时 flag 的合成判定（中间件 / lifespan / 启动门共用）。

    - `--auth-key K` 优先：直接视为 enabled；
    - 未初始化 + `--skip-init-gate`：视为 disabled（不生成安装密钥、不拦模块）；
    - 其余沿用 config 三态。
    """
    if _runtime_auth_key:
        return AUTH_MODE_ENABLED
    mode = vedal_auth_mode(cfg_or_data)
    if mode == AUTH_MODE_UNINITIALIZED and _runtime_skip_init_gate:
        return AUTH_MODE_DISABLED
    return mode


def effective_auth_key(cfg_or_data: Any) -> str:
    """当前生效的 auth_key：flag 覆盖 config；非 enabled 一律返回 ""。"""
    if _runtime_auth_key:
        return _runtime_auth_key
    if vedal_auth_mode(cfg_or_data) != AUTH_MODE_ENABLED:
        return ""
    value = _raw_auth_key(_config_data(cfg_or_data))
    return value if isinstance(value, str) else ""


def init_gate_blocks(cfg_or_data: Any) -> bool:
    """启动门判定：本进程是否应因"未初始化且没传 --skip-init-gate"拒绝启动。

    这是**引导护栏，不是安全边界**：它只阻止 `neuro` / `stream` 在管理员完成
    设置向导前跑起来，不能替代 vedal 的鉴权。
    """
    return effective_auth_mode(cfg_or_data) == AUTH_MODE_UNINITIALIZED


# ---------- 校验（不落地；vedal 保存配置时使用） ----------


def validate_config(data: Dict[str, Any]) -> None:
    """全量结构/类型/引用校验；不合法抛 ValueError（消息面向用户）。"""
    if not isinstance(data, dict):
        raise ValueError("配置根必须是 JSON 对象")

    server = data.get(SERVER_SCHEMA, {})
    if not isinstance(server, dict):
        raise ValueError("server 必须是对象")
    for key, kind in (("llm_services", REF_LLM), ("tts_services", REF_TTS)):
        reg = server.get(key, {})
        if reg is None:
            continue
        if not isinstance(reg, dict):
            raise ValueError(f"server.{key} 必须是以服务 id 为键的对象")
        for sid, entry in reg.items():
            _validate_service(kind, sid, entry)

    ns = data.get("neuro_sama", {})
    if ns and not isinstance(ns, dict):
        raise ValueError("neuro_sama 配置必须是对象")
    _check_ref(data, "neuro_sama", "model", REF_LLM)
    _check_ref(data, "neuro_sama", "tts", REF_TTS)
    for f in ("max_steps", "max_context_messages", "memory_char_limit", "caption_hide_ms", "caption_step_gap_ms"):
        if f in ns:
            _as_int(ns, f, 0)
    if "tool_timeout" in ns:
        _as_float(ns, "tool_timeout", 0)
    if not isinstance(ns.get("mcp_servers", []), list):
        raise ValueError("neuro_sama.mcp_servers 必须是列表")

    cb = _get_path(data.get("stream") or {}, "chatbot")
    _check_ref(data, "stream", "chatbot.model", REF_LLM)
    if cb is not None and not isinstance(cb, dict):
        raise ValueError("stream.chatbot 必须是对象")

    chess = _get_path(data.get("stream") or {}, "chess")
    if chess is not None and not isinstance(chess, dict):
        raise ValueError("stream.chess 必须是对象")
    if isinstance(chess, dict):
        for f in ("token", "base_url", "color"):
            if f in chess and not isinstance(chess[f], str):
                raise ValueError(f"stream.chess.{f} 必须是字符串")
        if "enabled" in chess and not isinstance(chess["enabled"], bool):
            raise ValueError("stream.chess.enabled 必须是布尔值")
        for f in ("ai_level", "clock_limit", "clock_increment"):
            if f in chess:
                _as_int(chess, f, 0)

    # 单 key 认证：auth_key 是不透明字符串，**缺失合法**（= 未初始化，走 setup 向导），
    # "" = 已初始化且显式关闭鉴权，非空 = 启用。没有格式要求（用户可以贴任意口令），
    # 只校验类型，未知键仍按既有纪律不枚举。
    vedal = data.get("vedal")
    if isinstance(vedal, dict) and "auth_key" in vedal:
        if not isinstance(vedal["auth_key"], str):
            raise ValueError("vedal.auth_key 必须是字符串")

    for name, schema in data.items():
        if name != SERVER_SCHEMA and not isinstance(schema, dict):
            raise ValueError(f"顶层 schema {name} 必须是对象")

    # 日志等级是每模块自己的开关（放 server 会广播 reload 到所有模块并掐断在途生成）。
    # 缺省合法（运行期回落 info）；显式给了就必须是取值域内的非空字符串。
    for name, schema in data.items():
        if name == SERVER_SCHEMA or not isinstance(schema, dict):
            continue
        if "log_level" not in schema:
            continue
        value = schema["log_level"]
        if not isinstance(value, str) or not value or value not in LOG_LEVELS:
            raise ValueError(
                f"{name}.log_level 必须是 {' / '.join(LOG_LEVELS)} 之一（当前: {value!r}）"
            )


def _validate_service(kind: str, sid: str, entry: Any) -> None:
    where = f"server.{'llm_services' if kind == REF_LLM else 'tts_services'}.{sid}"
    if not isinstance(entry, dict):
        raise ValueError(f"{where} 必须是对象")
    if kind == REF_LLM:
        for f in ("api_base_url", "api_key", "api_model_name", "display_name"):
            if f in entry and not isinstance(entry[f], str):
                raise ValueError(f"{where}.{f} 必须是字符串")
        if "api_extra_body" in entry and not isinstance(entry["api_extra_body"], dict):
            raise ValueError(f"{where}.api_extra_body 必须是 JSON 对象")
        if "timeout" in entry:
            _as_float(entry, "timeout", 0)
    else:
        t = str(entry.get("type") or "azure_tts")
        if t not in TTS_TYPES:
            raise ValueError(f"{where}.type 必须是 {' / '.join(TTS_TYPES)}（当前: {t!r}）")
        for f in ("azure_tts_region", "azure_tts_key", "display_name"):
            if f in entry and not isinstance(entry[f], str):
                raise ValueError(f"{where}.{f} 必须是字符串")
        if "timeout" in entry:
            _as_float(entry, "timeout", 0)


def _check_ref(data: Dict[str, Any], schema: str, dotted: str, kind: str) -> None:
    value = _get_path(data.get(schema) or {}, dotted)
    if value is None or value == "":
        return
    if not isinstance(value, str):
        raise ValueError(f"{schema}.{dotted} 必须是服务 id 字符串")
    if kind == REF_TTS and value in TTS_BUILTIN_IDS:
        return
    if value not in _services_of(data, kind):
        reg = "llm_services" if kind == REF_LLM else "tts_services"
        raise ValueError(f"{schema}.{dotted} 引用了不存在的服务 {value!r}（server.{reg}）")


# ---------- 加载 ----------


def resolve_workdir(cli_dir: Optional[str] = None) -> Path:
    """解析并确保工作目录存在；config.json 缺失时自动部署。"""
    workdir = Path(os.path.expanduser(cli_dir or DEFAULT_WORKDIR))
    workdir.mkdir(parents=True, exist_ok=True)
    _deploy_config_if_missing(workdir)
    for sub in MODULE_DATA_DIRS.values():
        (workdir / sub).mkdir(parents=True, exist_ok=True)
    return workdir


def _deploy_config_if_missing(workdir: Path) -> None:
    target = workdir / CONFIG_FILENAME
    if target.exists():
        return
    example = Path(__file__).parent / EXAMPLE_FILENAME
    shutil.copyfile(example, target)
    print(f"[neuro-simulator] 已创建初始配置: {target}")
    print("[neuro-simulator] 请打开 dashboard 的服务配置页填写 LLM/TTS 服务与模型引用。")


class Config:
    """工作目录 + config.json 加载；服务注册表与模块 schema 的解析入口。"""

    def __init__(self, workdir: Path) -> None:
        self.WORKDIR: Path = workdir
        self.DATA_DIR: Path = workdir / MODULE_DATA_DIRS["neuro_sama"]
        self.DB_PATH: Path = self.DATA_DIR / "data.db"
        self.reload()

    def reload(self) -> None:
        """重新读取 config.json，校验并刷新全部派生字段（热重载入口）。"""
        path = self.WORKDIR / CONFIG_FILENAME
        if not path.exists():
            raise FileNotFoundError(
                f"{CONFIG_FILENAME} not found in {self.WORKDIR}; "
                f"expected it to be deployed from {EXAMPLE_FILENAME} on first start."
            )
        with path.open("r", encoding="utf-8") as f:
            try:
                self.data: Dict[str, Any] = json.load(f) or {}
            except json.JSONDecodeError as e:
                raise ValueError(f"{CONFIG_FILENAME} 不是合法 JSON: {e}") from e
        validate_config(self.data)

        ns = self.module("neuro_sama")
        self.HOST: str = str(ns.get("host", "127.0.0.1"))
        self.PORT: int = _as_int(ns, "port", 8000)
        self.MAX_STEPS: int = _as_int(ns, "max_steps", 10)
        self.MAX_CONTEXT_MESSAGES: int = _as_int(ns, "max_context_messages", 60)
        self.TOOL_TIMEOUT: float = _as_float(ns, "tool_timeout", 60.0)
        self.MEMORY_CHAR_LIMIT: int = _as_int(ns, "memory_char_limit", 4000)
        self.CAPTION_HIDE_MS: int = _as_int(ns, "caption_hide_ms", 1000)
        self.CAPTION_STEP_GAP_MS: int = _as_int(ns, "caption_step_gap_ms", 1000)
        # MCP 已迁 DB（mcp_config 单行文档 + meta.mcp_seeded）：这里只保留旧键
        # 读取，供首次启动播种与还没被 dashboard 清掉 mcp_servers 的旧文件兼容。
        # 运行期增删改查走 neuro 的 /manage/mcp-servers，不再回读此字段。
        self.MCP_SERVERS: list = ns.get("mcp_servers", []) or []
        self.NEURO_MODEL_REF: str = str(ns.get("model") or "")
        self.NEURO_TTS_REF: str = str(ns.get("tts") or "")

    # ---- 通用访问 ----

    def module(self, name: str) -> Dict[str, Any]:
        """取某模块 schema 的原始 dict（不存在时返回空 dict）。"""
        value = self.data.get(name, {})
        return value if isinstance(value, dict) else {}

    def server(self) -> Dict[str, Any]:
        value = self.data.get(SERVER_SCHEMA, {})
        return value if isinstance(value, dict) else {}

    # ---- 服务解析（引用键 -> 运行时对象） ----

    def llm_service(self, ref: str) -> Optional[LLMService]:
        return get_llm_service(self.data, ref) if ref else None

    def tts_service(self, ref: str) -> Optional[TTSService]:
        return get_tts_service(self.data, ref) if ref else None

    def neuro_llm(self) -> Optional[LLMService]:
        """neuro_sama.model 引用的 LLM 服务；引用缺失/悬空返回 None。"""
        return self.llm_service(self.NEURO_MODEL_REF)

    def neuro_tts(self) -> Optional[TTSService]:
        """neuro_sama.tts 引用的 TTS 服务；""=关闭、"null"=内置虚拟、其余返回服务或 None。"""
        ref = self.NEURO_TTS_REF
        if not ref or ref == "null":
            return None
        return self.tts_service(ref)

    def service_usage(self) -> Dict[str, Dict[str, List[str]]]:
        return service_usage(self.data)


def module_url(cfg: Config, name: str) -> Optional[str]:
    """模块访问 URL：schema 的 external_url 优先，否则 http://{host}:{port}；未配置返回 None。

    vedal 的代理/健康检查与各模块间互访（如 stream 调 neuro）共用同一约定。
    """
    ns = cfg.module(name)
    ext = str(ns.get("external_url") or "").strip()
    if ext:
        return ext.rstrip("/")
    host, port = ns.get("host"), ns.get("port")
    if host and port is not None:
        return f"http://{host}:{port}"
    return None


_config: Optional[Config] = None


def init_config(cli_dir: Optional[str] = None) -> Config:
    """入口处调用一次：解析工作目录、加载配置。

    监听地址等全部参数只认 config.json（无 CLI 覆盖）——避免 reload()
    重读文件后抹掉 CLI 值造成的"内存配置与文件不一致"。
    运行期修改 host/port 需重启进程生效（uvicorn 监听地址不可热改）。
    """
    global _config
    workdir = resolve_workdir(cli_dir)
    _config = Config(workdir)
    return _config


def get_config() -> Config:
    """各模块获取配置的统一入口；未初始化时给出明确报错。"""
    if _config is None:
        raise RuntimeError(
            "Config not initialized: call init_config() at startup "
            "(the `neuro` entry point does this automatically)."
        )
    return _config

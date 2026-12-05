"""vedal 模块独立入口：vedal（pip install 后可执行文件）/ python -m neuro_simulator.vedal。

监听地址取 config.json 中 vedal schema 的 host/port（无 CLI 覆盖）。
启动参数：
    --dir/-D           工作目录（默认 ~/.config/neuro-simulator）
    --skip-init-gate   把"未初始化"视为已过闸：不生成安装密钥、鉴权按 disabled 跑
    --auth-key <key>   本次进程的有效 key（优先于 config；启动门视为 enabled）

注意 `--auth-key` 会出现在进程命令行（`/proc/cmdline` 可见），这是对
"CLI 不覆盖监听地址"先例的有意例外——key 可热生效，监听地址不能。
启动时写入 <workdir>/vedal.pid（防双开），退出时删除。
"""

import argparse
import os

import uvicorn

from .. import log_kit, pidfile
from ..config import (
    DEFAULT_WORKDIR,
    init_config,
    reset_runtime_flags,
    set_runtime_auth_key,
    set_runtime_skip_init_gate,
)
from .server import create_app

MODULE = "vedal"


def main() -> None:
    parser = argparse.ArgumentParser(description="Vedal management service (dashboard host + module manager)")
    parser.add_argument(
        "--dir", "-D",
        default=DEFAULT_WORKDIR,
        help=f"Working directory to read config.yaml from (default: {DEFAULT_WORKDIR})",
    )
    parser.add_argument(
        "--skip-init-gate",
        action="store_true",
        help="Treat an uninitialized config as already set up (no setup key, auth disabled)",
    )
    parser.add_argument(
        "--auth-key",
        default=None,
        metavar="KEY",
        help="Effective auth key for this process (overrides config; visible in /proc/cmdline)",
    )
    args = parser.parse_args()

    cfg = init_config(cli_dir=args.dir)
    # flag 在 main() 解析时定格到模块级运行时状态：cfg.reload() 之后仍然有效。
    reset_runtime_flags()
    set_runtime_auth_key(args.auth_key)
    set_runtime_skip_init_gate(args.skip_init_gate)
    # 尽早装 tee：本进程之后的所有输出（含 uvicorn 与 logging）都进
    # <workdir>/logs/<模块名>.log，与启动入口无关（手动跑也有日志）。
    log_kit.attach(cfg.WORKDIR, MODULE)
    # handler 必须绑在 attach 之后（要拿到 tee）。uvicorn 侧传 log_config=None，
    # 否则它会 dictConfig 把 uvicorn.access 的等级覆盖回 INFO。
    log_kit.apply_levels(log_kit.resolve_level(cfg.module(MODULE)))
    ns = cfg.module("vedal")
    host = str(ns.get("host", "127.0.0.1"))
    port = int(ns.get("port", 8100))
    print(f"[vedal] workdir: {cfg.WORKDIR}")

    try:
        pidfile.write_pid_file(cfg.WORKDIR, MODULE)
    except RuntimeError as e:
        print(f"[vedal] ERROR: {e}")
        raise SystemExit(1)
    print(f"[vedal] pid {os.getpid()} -> {pidfile.pid_file_path(cfg.WORKDIR, MODULE)}")

    app = create_app()
    # pid 文件的删除必须挂进 lifespan shutdown：uvicorn 优雅关闭后会把 SIGTERM
    # 重发给自己（capture_signals），进程在 uvicorn.run 的 finally 之前就被杀死。
    # 详见 pidfile.install_cleanup_on_shutdown 的说明。
    pidfile.install_cleanup_on_shutdown(app, cfg.WORKDIR, MODULE)

    try:
        uvicorn.run(app, host=host, port=port, log_config=None)
    finally:
        pidfile.remove_pid_file(cfg.WORKDIR, MODULE)


if __name__ == "__main__":
    main()

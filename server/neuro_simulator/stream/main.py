"""服务入口：stream（pip install 后的可执行文件）/ python -m neuro_simulator.stream.main。

启动参数（监听地址等全部取自 config.json 的 stream schema，无 CLI 覆盖）：
    --dir/-D           工作目录（默认 ~/.config/neuro-simulator）
    --skip-init-gate   绕过"vedal 尚未初始化"启动门（引导护栏，不是安全边界）

启动时写入 <workdir>/stream.pid（防双开，供 vedal 管理任何入口启动的实例），
退出时删除。配置中 `vedal.auth_key` 键缺失（未初始化）且没传 flag 时，
打印指引并以 exit code 2 退出。
"""

import argparse
import os

import uvicorn

from .. import log_kit, pidfile
from ..config import (
    DEFAULT_WORKDIR,
    init_config,
    init_gate_blocks,
    set_runtime_skip_init_gate,
)
from .server import create_app

MODULE = "stream"


def main() -> None:
    parser = argparse.ArgumentParser(description="Stream manager (viewer queue + streaming loop + UI host)")
    parser.add_argument(
        "--dir", "-D",
        default=DEFAULT_WORKDIR,
        help=f"Working directory to read config.yaml from (default: {DEFAULT_WORKDIR})",
    )
    parser.add_argument(
        "--skip-init-gate",
        action="store_true",
        help="Start even if vedal has not completed the setup wizard",
    )
    args = parser.parse_args()

    cfg = init_config(cli_dir=args.dir)
    # 尽早装 tee：本进程之后的所有输出（含 uvicorn 与 logging）都进
    # <workdir>/logs/<模块名>.log，与启动入口无关（手动跑也有日志）。
    log_kit.attach(cfg.WORKDIR, MODULE)
    # handler 必须绑在 attach 之后（要拿到 tee）。uvicorn 侧传 log_config=None，
    # 否则它会 dictConfig 把 uvicorn.access 的等级覆盖回 INFO。
    log_kit.apply_levels(log_kit.resolve_level(cfg.module(MODULE)))
    # 启动门必须在 attach 之后：拒绝也要落到日志死档里。
    set_runtime_skip_init_gate(args.skip_init_gate)
    if init_gate_blocks(cfg):
        print(
            "[stream] ERROR: vedal 尚未初始化（config 中缺少 vedal.auth_key）。"
            "请先启动 vedal 并在设置向导中完成初始化，或在命令行加 --skip-init-gate 旁路。"
        )
        raise SystemExit(2)
    ns = cfg.module(MODULE)
    host = str(ns.get("host", "127.0.0.1"))
    port = int(ns.get("port", 8200))
    print(f"[stream] workdir: {cfg.WORKDIR}")

    try:
        pidfile.write_pid_file(cfg.WORKDIR, MODULE)
    except RuntimeError as e:
        print(f"[stream] ERROR: {e}")
        raise SystemExit(1)
    print(f"[stream] pid {os.getpid()} -> {pidfile.pid_file_path(cfg.WORKDIR, MODULE)}")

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

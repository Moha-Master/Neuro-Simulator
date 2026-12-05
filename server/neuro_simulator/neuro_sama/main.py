"""服务入口：neuro（pip install 后的可执行文件）/ python -m neuro_simulator.neuro_sama。

启动参数（监听地址等全部取自 config.json，无 CLI 覆盖）：
    --dir/-D           工作目录（默认 ~/.config/neuro-simulator）
    --skip-init-gate   绕过"vedal 尚未初始化"启动门（引导护栏，不是安全边界）

启动时写入 <workdir>/neuro_sama.pid（防双开，供 vedal 管理任何入口启动的实例），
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

MODULE = "neuro_sama"


def main() -> None:
    parser = argparse.ArgumentParser(description="Neuro-Sama AI Agent server")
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
            "[neuro-sama] ERROR: vedal 尚未初始化（config 中缺少 vedal.auth_key）。"
            "请先启动 vedal 并在设置向导中完成初始化，或在命令行加 --skip-init-gate 旁路。"
        )
        raise SystemExit(2)
    print(f"[neuro-sama] workdir: {cfg.WORKDIR}")
    svc = cfg.neuro_llm()
    if cfg.NEURO_MODEL_REF and (svc is None or not svc.api_key or not svc.model):
        print(f"[neuro-sama] WARNING: 模型服务 {cfg.NEURO_MODEL_REF!r} 未完整定义，"
              f"请在 dashboard Configuration 页填写 server.llm_services。")
    elif not cfg.NEURO_MODEL_REF:
        print("[neuro-sama] WARNING: neuro_sama.model 未配置（对话将直接报错）。")

    try:
        pidfile.write_pid_file(cfg.WORKDIR, MODULE)
    except RuntimeError as e:
        print(f"[neuro-sama] ERROR: {e}")
        raise SystemExit(1)
    print(f"[neuro-sama] pid {os.getpid()} -> {pidfile.pid_file_path(cfg.WORKDIR, MODULE)}")

    app = create_app()
    # pid 文件的删除必须挂进 lifespan shutdown：uvicorn 优雅关闭后会把 SIGTERM
    # 重发给自己（capture_signals），进程在 uvicorn.run 的 finally 之前就被杀死。
    # 详见 pidfile.install_cleanup_on_shutdown 的说明。
    pidfile.install_cleanup_on_shutdown(app, cfg.WORKDIR, MODULE)

    try:
        uvicorn.run(app, host=cfg.HOST, port=cfg.PORT, log_config=None)
    finally:
        pidfile.remove_pid_file(cfg.WORKDIR, MODULE)


if __name__ == "__main__":
    main()

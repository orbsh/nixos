#!/usr/bin/env python3
"""isolated-display —— 给测试用的无头隔离显示。

起一个不挂在用户桌面上的合成器（wayland → sway headless；x11 → Xvfb），被测程序开在
它自己的显示里：不抢焦点、不进用户工作区。截图也从那个显示拿（grim / ImageMagick）。
会话是临时的：up 起，run/spawn/shot 用，down 拆。

常用节奏：
    isolated-display up wayland
    isolated-display spawn <被测程序> ...
    isolated-display shot /tmp/shot.png
    isolated-display run wtype -s 300 'hello'       # wayland 键盘：-s 让合成器先接上虚拟键盘
    isolated-display down
"""

import argparse
import json
import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

WAIT_SECONDS = 10.0
CONTROL_VARS = ("WAYLAND_DISPLAY", "DISPLAY", "NIRI_SOCKET", "SWAYSOCK",
                "HYPRLAND_INSTANCE_SIGNATURE")


def state_dir():
    base = os.environ.get("XDG_RUNTIME_DIR") or f"/tmp/isolated-display-{os.getuid()}"
    return Path(base) / "isolated-display"


def clean_env():
    """去掉会摸到用户桌面会话的环境变量；子进程只认会话自己给的显示。"""
    return {key: value for key, value in os.environ.items() if key not in CONTROL_VARS}


def parse_size(text):
    try:
        width, height = (int(part) for part in text.lower().split("x"))
    except ValueError:
        raise SystemExit(f"size 要写成 WxH（如 1280x720）：{text!r}")
    if width <= 0 or height <= 0:
        raise SystemExit(f"size 要正数：{text!r}")
    return width, height


def marker(session):
    return "sway" if session.get("type") == "wayland" else "Xvfb"


def process_alive(pid, expected):
    try:
        cmdline = Path(f"/proc/{pid}/cmdline").read_bytes().decode(errors="replace")
    except OSError:
        return False
    return expected in cmdline


def load_session():
    """读会话元数据，不管进程还在不在。"""
    try:
        return json.loads((state_dir() / "session.json").read_text())
    except (OSError, ValueError):
        return None


def alive_session(session):
    return session is not None and process_alive(session.get("pid", -1), marker(session))


def require_session():
    session = load_session()
    if not alive_session(session):
        raise SystemExit("没有隔离显示会话：先 isolated-display up wayland|x11")
    return session


def tail(path, limit=2000):
    try:
        return Path(path).read_text(errors="replace")[-limit:].strip()
    except OSError:
        return ""


def kill_group(pid):
    try:
        os.killpg(pid, signal.SIGTERM)
    except OSError:
        pass
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline and Path(f"/proc/{pid}").exists():
        time.sleep(0.05)
    if Path(f"/proc/{pid}").exists():
        try:
            os.killpg(pid, signal.SIGKILL)
        except OSError:
            pass


def wait_ready(proc, log_path, ready):
    """等到 ready() 给出真值；合成器提前退出（或超时）就把日志尾巴报出来。"""
    deadline = time.monotonic() + WAIT_SECONDS
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise SystemExit(f"合成器提前退出：\n{tail(log_path)}")
        found = ready()
        if found:
            return found
        time.sleep(0.05)
    kill_group(proc.pid)
    raise SystemExit(f"合成器 {WAIT_SECONDS:.0f}s 内没就绪：\n{tail(log_path)}")


def cleanup_x11(session):
    number = session["display"].lstrip(":")
    for path in (Path(f"/tmp/.X11-unix/X{number}"), Path(f"/tmp/.X{number}-lock")):
        try:
            path.unlink()
        except OSError:
            pass


def stop_session(session):
    kill_group(session["pid"])
    if session.get("type") == "x11":
        cleanup_x11(session)


def start_wayland(state, width, height):
    runtime = state / "runtime"
    runtime.mkdir()
    os.chmod(runtime, 0o700)
    conf = state / "sway.conf"
    conf.write_text(
        f"output HEADLESS-1 resolution {width}x{height}\n"
        "default_border none\n"
        "default_floating_border none\n"
    )
    env = clean_env()
    env.update({
        "XDG_RUNTIME_DIR": str(runtime),
        "WLR_BACKENDS": "headless",
        "WLR_RENDERER": "pixman",
        "WLR_HEADLESS_OUTPUTS": "1",
        "WLR_LIBINPUT_NO_DEVICES": "1",
    })
    log_path = state / "compositor.log"
    with open(log_path, "wb") as log:
        proc = subprocess.Popen(["sway", "-c", str(conf)], env=env, stdin=subprocess.DEVNULL,
                                stdout=log, stderr=subprocess.STDOUT, start_new_session=True)

    def ready():
        sockets = sorted(p for p in runtime.glob("wayland-*") if not p.name.endswith(".lock"))
        return sockets[0].name if sockets else None

    return {"type": "wayland", "pid": proc.pid, "wayland_display": wait_ready(proc, log_path, ready),
            "width": width, "height": height}


def free_display():
    for number in range(90, 120):
        if not Path(f"/tmp/.X11-unix/X{number}").exists() and not Path(f"/tmp/.X{number}-lock").exists():
            return number
    raise SystemExit("找不到空闲的 X 显示号（:90–:119 都被占）")


def start_x11(state, width, height):
    number = free_display()
    display = f":{number}"
    env = clean_env()
    env["DISPLAY"] = display
    log_path = state / "compositor.log"
    with open(log_path, "wb") as log:
        proc = subprocess.Popen(
            ["Xvfb", display, "-screen", "0", f"{width}x{height}x24", "-nolisten", "tcp",
             "-ac", "-noreset"],
            env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    wait_ready(proc, log_path, lambda: Path(f"/tmp/.X11-unix/X{number}").exists())
    return {"type": "x11", "pid": proc.pid, "display": display,
            "width": width, "height": height}


def session_env(session):
    env = clean_env()
    if session["type"] == "wayland":
        runtime = state_dir() / "runtime"
        env["XDG_RUNTIME_DIR"] = str(runtime)
        env["WAYLAND_DISPLAY"] = session["wayland_display"]
        sockets = sorted(runtime.glob("sway-ipc.*.sock"))
        if sockets:
            env["SWAYSOCK"] = str(sockets[0])
    else:
        env["DISPLAY"] = session["display"]
    return env


def command_from(parts):
    if parts and parts[0] == "--":
        parts = parts[1:]
    if not parts:
        raise SystemExit("缺命令：isolated-display run|spawn -- <命令…>")
    return parts


def cmd_up(args):
    width, height = parse_size(args.size)
    if alive_session(load_session()):
        raise SystemExit("已经有隔离显示会话在跑：先 isolated-display down")
    state = state_dir()
    shutil.rmtree(state, ignore_errors=True)
    state.mkdir(parents=True)
    os.chmod(state, 0o700)
    session = (start_wayland if args.type == "wayland" else start_x11)(state, width, height)
    (state / "session.json").write_text(json.dumps(session))
    print(f"{session['type']} {width}x{height} 会话就绪")


def cmd_run(args):
    session = require_session()
    command = command_from(args.command)
    try:
        return subprocess.call(command, env=session_env(session))
    except FileNotFoundError:
        raise SystemExit(f"找不到命令：{command[0]}")


def cmd_spawn(args):
    session = require_session()
    command = command_from(args.command)
    log_path = state_dir() / "app.log"
    try:
        proc = subprocess.Popen(command, env=session_env(session), stdin=subprocess.DEVNULL,
                                stdout=open(log_path, "ab"), stderr=subprocess.STDOUT,
                                start_new_session=True)
    except FileNotFoundError:
        raise SystemExit(f"找不到命令：{command[0]}")
    print(proc.pid)


def cmd_shot(args):
    session = require_session()
    out = Path(args.out).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    if session["type"] == "wayland":
        argv = ["grim", str(out)]
    else:
        argv = ["magick", "import", "-display", session["display"], "-window", "root", str(out)]
    done = subprocess.run(argv, env=session_env(session), capture_output=True, text=True)
    if done.returncode != 0:
        raise SystemExit(f"截图失败：{done.stderr.strip() or done.returncode}")
    print(out)


def cmd_down(args):
    session = load_session()
    if session is not None and alive_session(session):
        stop_session(session)
    elif session is not None and session.get("type") == "x11":
        cleanup_x11(session)
    shutil.rmtree(state_dir(), ignore_errors=True)
    print("会话已关闭")


def build_parser():
    parser = argparse.ArgumentParser(
        prog="isolated-display",
        description="给测试用的无头隔离显示（wayland=sway headless，x11=Xvfb）：不抢焦点、不进用户工作区。",
        epilog=(
            "示例：\n"
            "  isolated-display up wayland\n"
            "  isolated-display spawn foot -e sh          # 被测程序\n"
            "  isolated-display shot /tmp/shot.png\n"
            "  isolated-display run wtype -s 300 'hello'  # wayland 键盘（-s 等合成器接上虚拟键盘）\n"
            "  isolated-display run wlrctl pointer move 50 50\n"
            "  isolated-display down\n"
            "  isolated-display up x11\n"
            "  isolated-display run xdotool type hello    # x11 键盘\n"
            "  isolated-display run xdotool mousemove 100 100 click 1   # x11 指针\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="verb", required=True)
    up = sub.add_parser("up", help="启动隔离显示会话")
    up.add_argument("type", choices=("wayland", "x11"))
    up.add_argument("--size", default="1280x720", metavar="WxH")
    up.set_defaults(handler=cmd_up)
    run = sub.add_parser("run", help="在会话显示里前台跑命令")
    run.add_argument("command", nargs=argparse.REMAINDER)
    run.set_defaults(handler=cmd_run)
    spawn = sub.add_parser("spawn", help="在会话显示里后台起进程（stdout/stderr 进 app.log），打印 pid")
    spawn.add_argument("command", nargs=argparse.REMAINDER)
    spawn.set_defaults(handler=cmd_spawn)
    shot = sub.add_parser("shot", help="截会话显示的当前画面")
    shot.add_argument("out")
    shot.set_defaults(handler=cmd_shot)
    down = sub.add_parser("down", help="关闭会话并清理")
    down.set_defaults(handler=cmd_down)
    return parser


def main():
    args = build_parser().parse_args()
    result = args.handler(args)
    raise SystemExit(result or 0)


if __name__ == "__main__":
    main()

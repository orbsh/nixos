#!/usr/bin/env python3
"""通知 → 点击跳回发起处的公共实现。

三个发送端共用这一份：notify-send 包装、herdr CLI 包装、herdr 插件
（local.clickable-notify）。发送端只提供上下文（显式 target / pane id / 会话
cwd），解析目标、补 default 动作、等待点击、执行跳转都在这里。

为什么必须在发送端拦截：Noctalia 只把点击转发给提供了 default 动作（且排在
第一位）的发送方；herdr 0.9.5 自己发的 Notify 调用 actions 数组为空，它的
`notification show` 也没有 --action 选项。

作为模块 import；也可以直接执行（detach() 拉到后台跑的就是这个形状）：
    python3 notify_jump.py _send <target|-> <notify-send 参数...>

跳转脚本本身是 ~/.config/noctalia/herdr.py（nix 部署，store 里 444，只能经
python 执行）：它先抬 Ghostty 窗口，再做 herdr agent focus + workspace focus。
"""
import getpass
import json
import os
import subprocess
import sys

HOME = os.path.expanduser("~")
SOCKET = os.environ.get("HERDR_SOCKET_PATH") or os.path.join(HOME, ".config/herdr/herdr.sock")
JUMP_SCRIPT = os.path.join(HOME, ".config/noctalia/herdr.py")
ACTION_LABEL = "跳转"


def _profile_bin(name):
    return "/etc/profiles/per-user/" + getpass.getuser() + "/bin/" + name


def herdr_bin():
    return os.environ.get("HERDR_BIN_PATH") or _profile_bin("herdr")


def notify_bin():
    """真实 notify-send。不走 PATH：PATH 上可能就是本包装自己，会递归。"""
    return os.environ.get("NOTIFY_REAL") or "/run/current-system/sw/bin/notify-send"


def herdr_json(*args):
    """跑一条 herdr 只读命令并解析 JSON；读命令不需要 HERDR_ENV，只要 socket。"""
    env = dict(os.environ, HERDR_SOCKET_PATH=SOCKET)
    try:
        done = subprocess.run([herdr_bin(), *args], capture_output=True, text=True,
                              timeout=5, env=env, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    try:
        return json.loads(done.stdout)
    except json.JSONDecodeError:
        return None


def agents():
    """agent list 的条目（读命令只需要 socket，不需要 HERDR_ENV）。"""
    data = herdr_json("agent", "list") or {}
    return (data.get("result") or {}).get("agents") or []


def resolve(target=None, pane=None, cwd=None):
    """跳转目标：显式 target > 当前 pane > 按会话 cwd 反查。解析不到返回 None。

    cwd 的来源见 Hermes hook：常驻进程里的会话没有 pane id，只能拿 sessions.cwd
    去 agent list 里找那个目录的 agent pane；多个命中取 focused / 最近活跃的。
    """
    if target:
        return target
    if pane:
        if any(a.get("pane_id") == pane for a in agents()):
            return "agent:" + pane
        # 纯 shell pane 没有 agent 可精确聚焦，退到它所在的 workspace
        info = ((herdr_json("pane", "get", pane) or {}).get("result") or {}).get("pane") or {}
        ws = info.get("workspace_id")
        return "workspace:" + ws if ws else None
    if cwd:
        hits = [a for a in agents()
                if cwd in (a.get("cwd"), a.get("foreground_cwd"))]
        if hits:
            hits.sort(key=lambda a: (bool(a.get("focused")), a.get("state_change_seq") or 0))
            return "agent:" + hits[-1]["pane_id"]
    return None


def jump(target):
    if not target:
        return
    try:
        subprocess.run([sys.executable, JUMP_SCRIPT, "goto", target], timeout=10,
                       stdin=subprocess.DEVNULL, capture_output=True)
    except (OSError, subprocess.SubprocessError):
        pass


def send_blocking(argv, target):
    """带 default 动作发通知并阻塞到点击/超时，点击后跳到 target。

    Noctalia 把 body 左键折叠成 ActionInvoked("default")，notify-send 把动作键
    打到 stdout —— 所以这里等的是 "default"，不是标签。
    """
    try:
        done = subprocess.run([notify_bin(), "-A", "default=" + ACTION_LABEL, *argv],
                              capture_output=True, text=True)
    except OSError:
        return
    if done.stdout.strip() == "default":
        jump(target)


def detach(argv, target):
    """把阻塞等待放进独立会话的子进程，调用方立刻返回。"""
    subprocess.Popen([sys.executable, os.path.abspath(__file__), "_send", target or "-", *argv],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)


def main(argv):
    if len(argv) >= 3 and argv[1] == "_send":
        send_blocking(argv[3:], None if argv[2] == "-" else argv[2])
        return 0
    sys.exit("usage: notify_jump.py _send <target|-> <notify-send args...>")


if __name__ == "__main__":
    sys.exit(main(sys.argv))
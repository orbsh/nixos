#!/usr/bin/env python3
"""发通知：补 default 动作和目标 hint，发完就返回。

为什么要补动作：通知守护进程只把点击转发给声明了动作的发送方，而 notify-send
不带 -A 就没有动作。补上之后发送即返回 —— 谁也不用等着被点；点没点、点了跳哪
由 notify-jumpd 决定（它监听总线上的 ActionInvoked）。

为什么强制 -t 0：桌面上的消息没有时限，一直留到你清掉（Mod+Shift+Tab 清空）。调用方
写 -t 60000 之类的一律忽略 —— 一条消息该活多久不该由发送它的脚本临时决定，否则干完活
的提示会在你还没看见时就自己溜走。Noctalia 对带动作的通知本来也不执行 expire_timeout，
这里显式写 0 是为了换到别的守护进程时还是同一个行为。
"""
import os
import subprocess

ACTION_LABEL = "跳转"
TARGET_HINT = "x-jump-target"
NEVER_EXPIRE = "0"


def notify_bin():
    """真实 notify-send。不走 PATH：PATH 上可能就是包装自己，会递归。"""
    return os.environ.get("NOTIFY_REAL") or "/run/current-system/sw/bin/notify-send"


def strip_timeout(argv):
    """去掉调用方的时间参数（-t N、--expire-time=N、--expire-time N）。"""
    out = []
    skip = False
    for arg in argv:
        if skip:
            skip = False
            continue
        if arg in ("-t", "--expire-time"):
            skip = True
            continue
        if arg.startswith("--expire-time="):
            continue
        out.append(arg)
    return out


def send(argv, target):
    cmd = [notify_bin(), "-A", "default=" + ACTION_LABEL]
    if target:
        cmd.append("--hint=string:%s:%s" % (TARGET_HINT, target))
    cmd += strip_timeout(list(argv))
    cmd += ["-t", NEVER_EXPIRE]
    try:
        # libnotify 带 -A 时要等到「动作被选中」才退出（并把动作键打到 stdout）。这个等
        # 待是给调用方看结果的，而桌面上的 toast 在 Notify 返回时就已经落地了 —— 等两
        # 秒就掐掉子进程，免得每轮结束的 hook 陪着挂到超时。
        subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=2)
    except (OSError, subprocess.SubprocessError):
        pass
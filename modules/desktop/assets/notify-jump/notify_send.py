#!/usr/bin/env python3
"""发通知：补 default 动作和目标 hint，发完就返回。

为什么要补动作：通知守护进程只把点击转发给声明了动作的发送方，而 notify-send
不带 -A 就没有动作。补上之后发送即返回 —— 谁也不用等着被点；点没点、点了跳哪
由 notify-jumpd 决定（它监听总线上的 ActionInvoked）。
"""
import os
import subprocess

ACTION_LABEL = "跳转"
TARGET_HINT = "x-jump-target"


def notify_bin():
    """真实 notify-send。不走 PATH：PATH 上可能就是包装自己，会递归。"""
    return os.environ.get("NOTIFY_REAL") or "/run/current-system/sw/bin/notify-send"


def send(argv, target):
    cmd = [notify_bin(), "-A", "default=" + ACTION_LABEL]
    if target:
        cmd.append("--hint=string:%s:%s" % (TARGET_HINT, target))
    cmd += list(argv)
    try:
        subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        pass
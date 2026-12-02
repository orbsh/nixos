#!/usr/bin/env python3
"""herdr CLI 包装：唯一目的是把 `herdr notification show` 变成「可点击、点了
跳回发起处」。其余子命令原样转发给真实二进制（HERDR_REAL）。

背景（实测）：herdr 0.9.5 发到 org.freedesktop.Notifications 的 Notify 调用里
actions 数组是空的，而 Noctalia 只在发送方提供 default 动作（且排第一）时才把
点击转发回来 —— 所以 herdr 自己发的通知点了没反应。herdr 的
`notification show` 也没有 --action 之类选项（只有 --body/--position/--sound），
只能在发送端拦截。

拦截后立刻按 herdr 的 CLI 契约回复一行 JSON，调用方不必等到有人点击。
"""
import getpass
import os
import sys

HOME = os.path.expanduser("~")


def load_modules():
    """notify-jump 核心 + 本工具自己的 provider（providers/herdr.py）。"""
    sys.path.insert(0, os.path.join(HOME, ".config/notify-jump"))
    sys.path.insert(0, os.path.join(HOME, ".config/notify-jump/providers"))
    import herdr  # noqa: PLC0415 - providers/herdr.py
    import notify_send  # noqa: PLC0415
    return herdr, notify_send


def parse_show(args):
    """拆 `notification show` 的参数：title 是第一个非选项参数。"""
    title = None
    body = ""
    i = 0
    while i < len(args):
        a = args[i]
        if a in ("-h", "--help"):
            return None, "", "--help"
        if a == "--body":
            body = args[i + 1] if i + 1 < len(args) else ""
            i += 2
        elif a.startswith("--body="):
            body = a[len("--body="):]
            i += 1
        elif a in ("--sound", "--position"):
            i += 2
        elif a.startswith(("--sound=", "--position=")):
            i += 1
        elif a.startswith("-"):
            i += 1
        else:
            if title is None:
                title = a
            i += 1
    return title, body, None


def main(argv):
    real = (os.environ.get("HERDR_REAL")
            or "/etc/profiles/per-user/" + getpass.getuser() + "/bin/herdr")

    if argv[:2] != ["notification", "show"]:
        os.execv(real, [real, *argv])

    title, body, special = parse_show(argv[2:])
    if special == "--help" or not title:
        # 标题为空/显式要帮助：交回真实二进制，保持它的报错与帮助行为
        os.execv(real, [real, *argv])

    try:
        herdr, notify_send = load_modules()
    except Exception:
        os.execv(real, [real, *argv])

    # 发起通知的 pane：pane 内调用时 herdr 注入 HERDR_PANE_ID；否则退回当前焦点
    pane = os.environ.get("HERDR_PANE_ID") or ""
    if not pane:
        info = ((herdr.herdr_json("pane", "current") or {}).get("result") or {}).get("pane") or {}
        pane = info.get("pane_id") or ""
    target = herdr.pane_target(pane) if pane else None

    # 先把 CLI 契约回掉，再发通知
    print('{"id":"cli:notification:show","result":{"reason":"shown","shown":true,'
          '"type":"notification_show"}}', flush=True)

    text = body or (pane if target else "")
    # 60s：toast 的存活期就是 Mod+Tab 补点的有效期
    notify_send.send(["-a", "Herdr", "-t", "60000", title, text], target)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
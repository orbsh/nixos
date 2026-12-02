#!/usr/bin/env python3
"""notify-send 包装：让通知「可点击、点了跳回发起它的那个窗口」。

通知守护进程只在发送方提供 default 动作时才把点击转发回来，一般程序调
notify-send 不带动作，点击就是死的。这里补上动作和目标 hint。

契约：
  调用方自己带了 -A/--action（说明它要自己处理点击、依赖 stdout 里的动作键）
  → 原样交给真实二进制，绝不改它的行为。
  解析不到跳转目标（见 jump.resolve）→ 同样原样透传：通知照发，只是点击不承诺
  跳转。

目标来源（优先级在 jump.resolve 里）：JUMP_TARGET > 各工具的 provider 从环境
认领的上下文（如 HERDR_PANE_ID / JUMP_CWD）> 进程祖先链找 niri 窗口。第三级不
需要发送方配合：alacritty 里跑的命令、git hook、构建脚本都能回到自己的窗口。
浏览器不经过这里（它们直接走 D-Bus Notify，自己带 default 动作）。
"""
import os
import sys

HOME = os.path.expanduser("~")
sys.path.insert(0, os.path.join(HOME, ".config/notify-jump"))


def load_modules():
    """notify-jump 由 home-manager 装到 ~/.config/notify-jump/；缺了就只能透传。"""
    import jump  # noqa: PLC0415 - 故意放在可能失败的路径里
    import notify_send  # noqa: PLC0415
    return jump, notify_send


def main(argv):
    real = os.environ.get("NOTIFY_REAL") or "/run/current-system/sw/bin/notify-send"

    # hook / 常驻进程上下文没有 D-Bus 地址：补缺省，否则 libnotify 直接发不出去。
    os.environ.setdefault(
        "DBUS_SESSION_BUS_ADDRESS",
        "unix:path=" + (os.environ.get("XDG_RUNTIME_DIR")
                        or "/run/user/" + str(os.getuid())) + "/bus",
    )

    try:
        jump, notify_send = load_modules()
    except Exception:
        os.execv(real, [real, *argv])

    if any(a in ("-A", "--action") or a.startswith("--action=") for a in argv):
        os.execv(real, [real, *argv])

    # --version / --help 之类的自省调用不归这里管
    if any(a in ("-h", "--help", "-v", "--version") for a in argv):
        os.execv(real, [real, *argv])

    target = jump.resolve(os.environ)
    if not target:
        os.execv(real, [real, *argv])

    notify_send.send(argv, target)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
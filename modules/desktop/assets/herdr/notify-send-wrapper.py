#!/usr/bin/env python3
"""notify-send 包装：让通知「可点击、点了跳回发起它的那个 pane」。

Noctalia 只在发送方提供 default 动作（且排在第一位）时才把点击转发回来，
一般程序调 notify-send 不带动作，点击就是死的。这里补上动作。

契约：
  调用方自己带了 -A/--action（说明它要自己处理点击、依赖 stdout 里的动作键）
  → 原样交给真实二进制，绝不改它的行为。
  解析不到跳转目标（见 notify_jump.resolve）→ 同样原样透传：通知照发，只是
  点击不承诺跳转。

上下文由发送方给，三个变量任选其一（优先级见 notify_jump.resolve）：
  JUMP_TARGET  显式 agent:<pane> / workspace:<ws>
  HERDR_PANE_ID  pane 内自动有
  JUMP_CWD      会话目录（Hermes hook 用：常驻进程里的会话没有 pane id）
"""
import os
import sys

HOME = os.path.expanduser("~")


def load_jump():
    """notify_jump.py 由 home-manager 装到 ~/.config/herdr/；缺了就只能透传。"""
    sys.path.insert(0, os.path.join(HOME, ".config/herdr"))
    import notify_jump  # noqa: PLC0415 - 故意放在可能失败的路径里
    return notify_jump


def main(argv):
    real = os.environ.get("NOTIFY_REAL") or "/run/current-system/sw/bin/notify-send"

    # hook / 常驻进程上下文没有 D-Bus 地址：补缺省，否则 libnotify 直接发不出去。
    # （Hermes hook 自己也补，因为它在包装层缺失时会退回裸二进制。）
    os.environ.setdefault(
        "DBUS_SESSION_BUS_ADDRESS",
        "unix:path=" + (os.environ.get("XDG_RUNTIME_DIR")
                        or "/run/user/" + str(os.getuid())) + "/bus",
    )

    try:
        nj = load_jump()
    except Exception:
        os.execv(real, [real, *argv])

    if any(a in ("-A", "--action") or a.startswith("--action=") for a in argv):
        os.execv(real, [real, *argv])

    # --version / --help 之类的自省调用不归这里管
    if any(a in ("-h", "--help", "-v", "--version") for a in argv):
        os.execv(real, [real, *argv])

    target = nj.resolve(
        target=os.environ.get("JUMP_TARGET"),
        pane=os.environ.get("HERDR_PANE_ID"),
        cwd=os.environ.get("JUMP_CWD"),
    )
    if not target:
        os.execv(real, [real, *argv])

    nj.detach(argv, target)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
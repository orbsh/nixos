#!/usr/bin/env python3
"""notify-jumpd：点击通知 → 跳回发起处。被动监听，不改任何通知内容。

只读会话总线上的 org.freedesktop.Notifications 流量：

  Notify 调用       记下 sender 的目标（hint 优先，否则 sender pid 的祖先链窗口）
  method_return     用 reply_serial 关联出通知 id
  ActionInvoked     用户点了动作键（只认 default）→ jump.focus(目标)
  NotificationClosed 清掉映射

发送端（notify-send 包装、各工具的插件）只补一个 default 动作和一个
x-jump-target hint，发完即退 —— 谁也不用等点击，谁也不实现跳转。

只依赖 niri（IPC 细节见 lib.py）和各工具自己的 provider；通知守护进程是
Noctalia、mako、dunst 还是 swaync 都无所谓，只要它按规范发 ActionInvoked。

用法：notifyd.py [-d]    （-d 打 debug 日志到 stderr，systemd 下进 journal）
"""
import logging
import os
import sys

import dbus
import dbus.bus
import dbus.lowlevel
from dbus.mainloop.glib import DBusGMainLoop
from gi.repository import GLib

sys.path.insert(0, os.path.join(os.path.expanduser("~"), ".config/notify-jump"))
import jump  # noqa: E402 - 跳转核心只有一份

DBUS_NAME = "org.freedesktop.DBus"
DBUS_PATH = "/org/freedesktop/DBus"
NOTIFY_IFACE = "org.freedesktop.Notifications"
TARGET_HINT = "x-jump-target"
ACTION_DEFAULT = "default"
# 点击映射只按条数封顶。toast 是 -t 0（一直留到你清），按时间丢掉映射就会让「屏幕上
# 还看得见、点了却什么都不发生」变成常态 —— 映射的寿命必须跟着它指向的那个 toast。
CLICK_MAP_MAX = 500
PID_CACHE_MAX = 512

log = logging.getLogger("notify-jumpd")


def bus_address():
    addr = os.environ.get("DBUS_SESSION_BUS_ADDRESS")
    if addr:
        return addr
    runtime = os.environ.get("XDG_RUNTIME_DIR") or "/run/user/%d" % os.getuid()
    return "unix:path=" + runtime + "/bus"


class Notifyd:
    def __init__(self, lookup):
        self.lookup = lookup
        self.pending = {}   # (caller, serial) -> (target, replaces_id)
        self.notifs = {}    # notif_id -> target（点击时用；toast 还在就留着）
        self.pids = {}      # bus name -> pid

    # ── 总线事件 ──────────────────────────────────────────────
    def filter(self, _conn, msg):
        try:
            kind = msg.get_type()
            if kind == dbus.lowlevel.MESSAGE_TYPE_METHOD_CALL:
                if msg.get_member() == "Notify":
                    self.on_notify(msg)
            elif kind == dbus.lowlevel.MESSAGE_TYPE_METHOD_RETURN:
                self.on_return(msg)
            elif kind == dbus.lowlevel.MESSAGE_TYPE_SIGNAL:
                member = msg.get_member()
                if member == "ActionInvoked":
                    self.on_action(msg)
                elif member == "NotificationClosed":
                    self.on_closed(msg)
        except Exception:  # 总线上的任何畸形消息都不该弄死守护进程
            log.exception("failed to handle message %s", msg.get_member())
        return dbus.lowlevel.HANDLER_RESULT_HANDLED

    def on_notify(self, msg):
        args = msg.get_args_list()
        if len(args) < 8:
            return
        hints = args[6] or {}
        replaces = int(args[1])
        target = None
        try:
            raw = hints.get(TARGET_HINT)
        except (KeyError, TypeError):
            raw = None
        if raw:
            target = str(raw)
        else:
            # 发送进程此刻一定还活着：没给 hint 时按它的祖先链找窗口。
            pid = self.pid_of(msg.get_sender())
            target = jump.lib.ancestry_window(start=pid) if pid else None
            log.debug("no hint; sender pid=%s -> %s", pid, target)
        self.pending[(msg.get_sender(), msg.get_serial())] = (target, replaces)
        log.debug("notify from %s -> %s (replaces %d)", msg.get_sender(), target, replaces)

    def on_return(self, msg):
        item = self.pending.pop((msg.get_destination(), msg.get_reply_serial()), None)
        if item is None:
            return  # 别的接口的返回，与通知无关
        target, replaces = item
        args = msg.get_args_list()
        if not args:
            return
        notif_id = int(args[0])
        if not target:
            log.debug("notif %d has no jump target", notif_id)
            return
        self.notifs[notif_id] = target
        if replaces:
            self.notifs[replaces] = target
        jump.lib.remember(notif_id, target)  # Mod+Tab 的待办队列（出栈式，一条一条往回点）
        self.prune()
        log.info("notif %d -> %s", notif_id, target)

    def on_action(self, msg):
        args = msg.get_args_list()
        if len(args) < 2:
            return
        notif_id, action = int(args[0]), str(args[1])
        if action != ACTION_DEFAULT:
            return  # 应用自己的按钮，不该把焦点抢走
        entry = self.notifs.get(notif_id)
        if not entry:
            log.debug("action on unknown notif %d", notif_id)
            return
        log.info("clicked notif %d -> %s", notif_id, entry)
        jump.focus(entry)

    def on_closed(self, msg):
        args = msg.get_args_list()
        if args:
            nid = int(args[0])
            self.notifs.pop(nid, None)
            jump.lib.forget(nid)  # 已经不在屏幕上了，别再让 Mod+Tab 去点它

    # ── 辅助 ─────────────────────────────────────────────────
    def pid_of(self, sender):
        if sender in self.pids:
            return self.pids[sender]
        try:
            # call_blocking 的签名是 (..., method, signature="", args=())：参数必须
            # 作为元组传入，直接跟在签名后面会被当成可迭代对象逐字符拆开。
            pid = int(self.lookup.call_blocking(
                DBUS_NAME, DBUS_PATH, DBUS_NAME,
                "GetConnectionUnixProcessID", "s", (sender,)))
        except (dbus.DBusException, TypeError, ValueError):
            pid = 0
        if len(self.pids) >= PID_CACHE_MAX:
            self.pids.clear()
        self.pids[sender] = pid
        return pid or None

    def prune(self):
        """点击映射只按条数封顶（dict 保持插入顺序，从头删最老的）。"""
        while len(self.notifs) > CLICK_MAP_MAX:
            self.notifs.pop(next(iter(self.notifs)))


def main(argv):
    logging.basicConfig(
        level=logging.DEBUG if "-d" in argv or "--debug" in argv else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        stream=sys.stderr,
    )
    address = bus_address()
    os.environ.setdefault("DBUS_SESSION_BUS_ADDRESS", address)
    DBusGMainLoop(set_as_default=True)

    monitor = dbus.bus.BusConnection(address)
    lookup = dbus.bus.BusConnection(address)
    rules = ["interface='%s'" % NOTIFY_IFACE, "type='method_return'"]
    monitor.call_blocking(DBUS_NAME, DBUS_PATH, "org.freedesktop.DBus.Monitoring",
                          "BecomeMonitor", "asu", (rules, 0))
    daemon = Notifyd(lookup)
    jump.lib.clear_pending()  # 启动前那些通知的 id 拿不到，队列只能从零开始
    monitor.add_message_filter(daemon.filter)

    loop = GLib.MainLoop()

    def stop(*_args):
        log.info("stopping")
        loop.quit()

    import signal
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    log.info("monitoring notifications (pid=%d, providers=%s)",
             os.getpid(), [m.__name__ for m in jump.providers()])
    loop.run()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
#!/usr/bin/env python3
"""通知跳转的底座：定位外部命令、niri IPC、进程祖先链、收走通知。

只有这里碰桌面会话（niri + 会话总线）。jump.py 是跳转核心（窗口目标 + provider 分发），
providers/ 是各工具自己的内部跳转（herdr 的 pane/workspace 等）。
"""
import contextlib
import glob
import json
import os
import shutil
import sqlite3
import subprocess
import time

# ── 待处理通知队列 ────────────────────────────────────────────
#
# 为什么是 SQLite 而不是一个 json 文件：这个队列有两条独立的写入路径 —— 守护进程记
# 「新来的 / 关掉的」，jump.py 记「我跳过这条了」。整文件读-改-写在这种双写下会丢条目；
# 而一条通知关掉只是「删一行」，不该重写整个列表。
DB_PATH = os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"),
                       "notify-jump", "pending.db")

# 队列只在通知真的消失时删行：jump.py 取走一条、守护进程收到 NotificationClosed 删
# 一条、守护进程启动时清空。不按时间淘汰 —— toast 是 -t 0（一直留到你清），按时间清
# 队列只会让「屏幕上还看得见、Mod+Tab 却按不动」变成常态。条数上界只是兜底：通知没
# 被关掉就丢了（通知服务器重启之类）时，不至于让陈旧目标永远排在队首。
PENDING_MAX_ROWS = 200


def _connect():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=5)
    conn.execute("PRAGMA journal_mode=WAL")  # 守护进程写着，jump.py 也能读
    conn.execute("CREATE TABLE IF NOT EXISTS pending ("
                 "id INTEGER PRIMARY KEY, target TEXT NOT NULL, ts REAL NOT NULL)")
    return conn


@contextlib.contextmanager
def _conn():
    conn = _connect()
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def remember(notif_id, target, now=None):
    """记一条还能跳的通知（同一 id 重复记只覆盖）。"""
    if not notif_id or not target:
        return
    try:
        with _conn() as conn:
            conn.execute("INSERT OR REPLACE INTO pending (id, target, ts) VALUES (?,?,?)",
                         (int(notif_id), target, time.time() if now is None else now))
            conn.execute("DELETE FROM pending WHERE id IN ("
                         "SELECT id FROM pending ORDER BY ts DESC LIMIT -1 OFFSET ?)",
                         (PENDING_MAX_ROWS,))
    except (sqlite3.Error, TypeError, ValueError):
        pass


def forget(notif_id):
    """这条通知已经不在屏幕上了（关掉/被点了）。"""
    try:
        with _conn() as conn:
            conn.execute("DELETE FROM pending WHERE id=?", (int(notif_id),))
    except (sqlite3.Error, TypeError, ValueError):
        pass


def clear_pending():
    """清空整条队列（守护进程启动时用：它拿不到启动前那些通知的 id）。"""
    try:
        with _conn() as conn:
            conn.execute("DELETE FROM pending")
    except sqlite3.Error:
        pass


def take_pending():
    """取走最新一条并出栈，返回 (id, target)；没有可跳的就 None。

    出栈是为了让 Mod+Tab 能一条一条往回点：跳过的不会再出现。这里不看时间 —— 一条
    通知只要还在屏幕上，它就还值得跳。
    """
    try:
        with _conn() as conn:
            row = conn.execute(
                "SELECT id, target FROM pending ORDER BY ts DESC LIMIT 1").fetchone()
            if row is None:
                return None
            conn.execute("DELETE FROM pending WHERE id=?", (row[0],))
        return int(row[0]), row[1]
    except sqlite3.Error:
        return None


def which(name):
    """定位外部命令。hook / 守护进程的 PATH 不一定含 home-manager profile
    （niri、herdr 都在 /etc/profiles/per-user/<user>/bin）。"""
    found = shutil.which(name)
    if found:
        return found
    cands = sorted(glob.glob("/etc/profiles/per-user/*/bin/" + name))
    cands += ["/run/current-system/sw/bin/" + name,
              os.path.expanduser("~/.nix-profile/bin/" + name)]
    for cand in cands:
        if os.path.exists(cand):
            return cand
    return None


def niri_socket():
    """niri IPC socket。包装层常在无会话环境的进程里跑，NIRI_SOCKET 不一定在。"""
    env = os.environ.get("NIRI_SOCKET")
    if env and os.path.exists(env):
        return env
    hits = sorted(glob.glob("/run/user/%d/niri.wayland-*.sock" % os.getuid()))
    return hits[0] if hits else None


def _niri(*args):
    sock = niri_socket()
    if not sock:
        return None
    env = dict(os.environ, NIRI_SOCKET=sock)
    niri = which("niri") or "niri"
    try:
        return subprocess.run([niri, *args], capture_output=True, text=True,
                              timeout=5, env=env, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None


def niri_json(*args):
    done = _niri("msg", "--json", *args)
    if done is None or done.returncode != 0:
        return None
    try:
        return json.loads(done.stdout)
    except json.JSONDecodeError:
        return None


def niri_action(*args):
    _niri("msg", "action", *args)


def close_notification(notif_id):
    """收走一条通知：org.freedesktop.Notifications.CloseNotification。

    键盘补点（Mod+Tab）没有「点击」这个语义，守护进程不会自己收起 toast，所以跳完
    由这里关掉。用规范方法而不是某个守护进程的 IPC —— 换 mako/dunst/swaync 一样有效。
    """
    if not notif_id:
        return False
    try:
        nid = int(notif_id)
    except (TypeError, ValueError):
        return False
    env = dict(os.environ)
    env.setdefault("DBUS_SESSION_BUS_ADDRESS",
                   "unix:path=" + (env.get("XDG_RUNTIME_DIR")
                                   or "/run/user/%d" % os.getuid()) + "/bus")
    dbus_send = which("dbus-send") or "dbus-send"
    try:
        done = subprocess.run(
            [dbus_send, "--session", "--type=method_call",
             "--dest=org.freedesktop.Notifications",
             "/org/freedesktop/Notifications",
             "org.freedesktop.Notifications.CloseNotification",
             "uint32:%d" % nid],
            capture_output=True, timeout=5, env=env, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def ppid(pid):
    try:
        with open("/proc/%d/stat" % pid, "rb") as handle:
            raw = handle.read().decode("utf-8", "replace")
    except OSError:
        return 0
    # comm 可能带空格和括号，从最后一个 ')' 之后切：pid (comm) state ppid ...
    try:
        return int(raw.rsplit(")", 1)[1].split()[1])
    except (IndexError, ValueError):
        return 0


def ancestry_window(start=None, limit=8):
    """按进程祖先链找它所在的 niri 窗口。

    在终端里跑的任何程序（alacritty 里的一条命令、git hook、构建脚本）都适用：
    祖先里第一个持有 niri 窗口的 pid 就是它的窗口。找不到返回 None。
    """
    windows = {w.get("pid"): w for w in (niri_json("windows") or [])}
    if not windows:
        return None
    pid = os.getppid() if start is None else start
    for _ in range(limit):
        if pid <= 1:
            break
        win = windows.get(pid)
        if win is not None:
            return "window:%d" % win["id"]
        pid = ppid(pid)
    return None
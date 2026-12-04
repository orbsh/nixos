#!/usr/bin/env python3
"""herdr 的内部跳转：agent:<pane_id> / workspace:<ws_id>。

核心只认 niri 窗口；herdr 的 pane 和 workspace 在它自己的窗口内部，所以这里多做
三件事：

  1) 先把承载 herdr 的 Ghostty 窗口抬到前台 —— herdr focus 只切内部 pane，
     窗口不在前台时看不见效果
  2) herdr 0.9 multi-client：agent.focus 只更新焦点/seen，画面跟 workspace.focus
     走，所以 agent 目标要两步
  3) 记 MRU（Noctalia 启动器按它排序）；agent 跳转同时记 agent 和 workspace 两条，
     否则启动器里 workspace 行与 agent 行的排序会对不上

上下文认领（resolve_env）：HERDR_PANE_ID（pane 内自动有）；JUMP_CWD（Hermes hook
这类常驻进程里的会话没有 pane id，只能拿会话目录去 agent list 里找）。
"""
import json
import os
import sqlite3
import subprocess
import time

import lib  # ~/.config/notify-jump 已在 sys.path（jump.py 插入）

HOME = os.path.expanduser("~")
GHOSTTY_APP_ID = "com.mitchellh.ghostty"  # niri windows 里 ghostty 的 app-id（实测）
MRU_DB = os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.join(HOME, ".cache"),
                      "herdr-menu", "mru.db")


def herdr_socket():
    return os.environ.get("HERDR_SOCKET_PATH") or os.path.join(HOME, ".config/herdr/herdr.sock")


def herdr_json(*args):
    """跑一条 herdr 只读命令并解析 JSON；读命令只需要 socket，不要 HERDR_ENV。"""
    herdr = lib.which("herdr")
    if not herdr:
        return None
    env = dict(os.environ, HERDR_SOCKET_PATH=herdr_socket())
    try:
        done = subprocess.run([herdr, *args], capture_output=True, text=True,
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
    data = herdr_json("agent", "list") or {}
    return (data.get("result") or {}).get("agents") or []


def raise_window(app_id=GHOSTTY_APP_ID):
    for win in lib.niri_json("windows") or []:
        if win.get("app_id") == app_id:
            lib.niri_action("focus-window", "--id", str(win["id"]))
            return True
    return False


def mru_touch(value):
    """记录一次跳转（MRU）：upsert 时间戳。失败静默（MRU 是纯增益）。"""
    try:
        os.makedirs(os.path.dirname(MRU_DB), exist_ok=True)
        conn = sqlite3.connect(MRU_DB)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("""CREATE TABLE IF NOT EXISTS mru(
                          value TEXT PRIMARY KEY,
                          ts REAL NOT NULL)""")
        conn.execute("""INSERT INTO mru(value, ts) VALUES(?, ?)
                        ON CONFLICT(value) DO UPDATE SET ts=excluded.ts""",
                     (value, time.time()))
        conn.commit()
        conn.close()
    except sqlite3.Error:
        pass


def pane_target(pane):
    if any(a.get("pane_id") == pane for a in agents()):
        return "agent:" + pane
    # 纯 shell pane 没有 agent 可精确聚焦，退到它所在的 workspace
    info = ((herdr_json("pane", "get", pane) or {}).get("result") or {}).get("pane") or {}
    ws = info.get("workspace_id")
    return "workspace:" + ws if ws else None


def _shared_prefix(a, b):
    """两个绝对路径共同到第几段（按目录边界数，不切字符串）。"""
    depth = 0
    for x, y in zip(a.split("/"), b.split("/")):
        if x != y:
            break
        depth += 1
    return depth


def cwd_target(cwd):
    """会话目录 → 它的 pane：精确相等之外，会话目录落在 pane 目录下面也算命中。

    hermes 会话常开在 pane 仓库的子目录里（…/aura/crates/aura 之于 …/aura），按相等比
    就漏了。只在「会话目录在 pane 目录之下」这个方向放宽 —— 反过来（pane 比会话更
    深）认领等于让 /home/master 这种公共上级一次命中一串 pane。多处命中时精确相等
    优先，其次共同路径越长越优先，再按 pane 自己记的 focused / 活跃程度。
    """
    wanted = os.path.normpath(cwd).rstrip("/")
    best = None
    for agent in agents():
        for pane_cwd in (agent.get("foreground_cwd"), agent.get("cwd")):
            if not pane_cwd:
                continue
            pane = os.path.normpath(pane_cwd).rstrip("/")
            if not pane:
                continue  # pane 的 cwd 就是 /：它不是任何东西的前缀
            if pane == wanted:
                depth = 1 << 30
            elif wanted.startswith(pane + "/"):
                depth = _shared_prefix(pane, wanted)
            else:
                continue
            key = (depth, bool(agent.get("focused")), agent.get("state_change_seq") or 0)
            if best is None or key > best[0]:
                best = (key, agent)
    return "agent:" + best[1]["pane_id"] if best else None


def resolve_env(env):
    pane = env.get("HERDR_PANE_ID")
    if pane:
        return pane_target(pane)
    cwd = env.get("JUMP_CWD")
    if cwd:
        return cwd_target(cwd)
    return None


def focus(target):
    if not target:
        return False
    kind, _, rest = target.partition(":")
    if kind not in ("agent", "workspace") or not rest:
        return False
    raise_window()
    herdr = lib.which("herdr")
    if not herdr:
        return False
    env = dict(os.environ, HERDR_SOCKET_PATH=herdr_socket())
    if kind == "agent":
        ws_id = rest.split(":")[0]
        subprocess.run([herdr, "agent", "focus", rest], capture_output=True, env=env)
        done = subprocess.run([herdr, "workspace", "focus", ws_id], capture_output=True, env=env)
        if done.returncode == 0:
            mru_touch("agent:" + rest)
            mru_touch("workspace:" + ws_id)
        return done.returncode == 0
    done = subprocess.run([herdr, "workspace", "focus", rest], capture_output=True, env=env)
    if done.returncode == 0:
        mru_touch("workspace:" + rest)
    return done.returncode == 0
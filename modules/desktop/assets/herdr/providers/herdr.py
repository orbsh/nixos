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


def cwd_target(cwd):
    hits = [a for a in agents() if cwd in (a.get("cwd"), a.get("foreground_cwd"))]
    if not hits:
        return None
    hits.sort(key=lambda a: (bool(a.get("focused")), a.get("state_change_seq") or 0))
    return "agent:" + hits[-1]["pane_id"]


def resolve_env(env):
    pane = env.get("HERDR_PANE_ID")
    if pane:
        return pane_target(pane)
    cwd = env.get("JUMP_CWD")
    if cwd:
        return cwd_target(cwd)
    return None


def reap(targets):
    """pane 又回到 working → 之前那条「等你操作」提示已经没有意义了。

    只认 working：done/idle 的提示要留给用户点，blocked 的提示当然还成立。
    """
    wanted = [t for t in targets if t.startswith("agent:")]
    if not wanted:
        return []
    state = {a.get("pane_id"): a.get("agent_status") for a in agents()}
    return [t for t in wanted if state.get(t.split(":", 1)[1]) == "working"]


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
"""herdr provider：agent / 未被占用的 workspace 菜单（原 /h 前缀）。

行为与 walker 时代的 menus:herdr 等价：agents 在前、没人占用的 workspace 补在后，
按状态分组（done → blocked → working → 其余），组内按 MRU。

payload 搭车方式：launcher 只回传显示文本，且行里多一列会被当成描述显示出来，
所以激活时重跑一次 records() 用（原样行 / 标题 / 目录短名）三级匹配把 value 找回来。
"""

import glob
import importlib
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys

import core

PREFIX = "h"
LABEL = "herdr"
GLYPH = "users"

ACTIONS = {}

_STATUS_RANK = {"done": 0, "blocked": 1, "working": 2}

MRU_DB = os.path.join(os.environ.get("XDG_CACHE_HOME", os.path.expanduser("~/.cache")),
                      "herdr-menu", "mru.db")

SOCKET = os.environ.get("HERDR_SOCKET_PATH") or os.path.join(
    os.path.expanduser("~"), ".config/herdr/herdr.sock")


def _which(name):
    """启动器派生的进程 PATH 里可能没有 home-manager 的 profile（见 core.note 的说明）。"""
    found = shutil.which(name)
    if found:
        return found
    for c in sorted(glob.glob(f"/etc/profiles/per-user/*/bin/{name}")) + [
              f"/run/current-system/sw/bin/{name}",
              os.path.expanduser(f"~/.nix-profile/bin/{name}")]:
        if os.path.exists(c):
            return c
    return None


def _snapshot_socket():
    """直接问 herdr 的 API socket 要一次运行时快照（3ms，CLI 是 81ms）。"""
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(1.0)
            s.connect(SOCKET)
            s.sendall(b'{"id":"herdr-menu","method":"session.snapshot","params":{}}\n')
            buf = b""
            while b"\n" not in buf:
                chunk = s.recv(65536)
                if not chunk:
                    return None
                buf += chunk
    except OSError:
        return None
    try:
        reply = json.loads(buf.split(b"\n", 1)[0])
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    snap = (reply.get("result") or {}).get("snapshot")
    return snap if isinstance(snap, dict) else None


def _snapshot():
    snap = _snapshot_socket()
    if snap is not None:
        return snap
    herdr = _which("herdr")
    if not herdr:
        return None
    out = subprocess.run([herdr, "api", "snapshot"], capture_output=True, text=True)
    if out.returncode != 0:
        return None
    try:
        data = json.loads(out.stdout)
    except json.JSONDecodeError:
        return None
    snap = (data.get("result") or {}).get("snapshot")
    return snap if isinstance(snap, dict) else None


def _mru_order():
    try:
        conn = sqlite3.connect(f"file:{MRU_DB}?mode=ro", uri=True)
        rows = conn.execute("SELECT value, ts FROM mru").fetchall()
        conn.close()
    except sqlite3.Error:
        return {}
    return {value: i for i, (value, _ts) in enumerate(sorted(rows, key=lambda r: -r[1]))}


def _mru_index(mru, value):
    """agent 行同时看它所属 workspace 的 MRU，取更靠前的一次（跳 workspace 记的是后者）。"""
    idx = mru.get(value)
    if value.startswith("agent:"):
        other = mru.get("workspace:" + value.split(":")[1])
        if other is not None and (idx is None or other < idx):
            idx = other
    return idx if idx is not None else len(mru)


def _rows():
    """全量候选，已排序；过滤交给 launcher 自己。"""
    snap = _snapshot()
    if snap is None:
        return []
    agents = snap.get("agents") or []
    occupied = {a.get("workspace_id") for a in agents if a.get("workspace_id")}
    others = [ws for ws in (snap.get("workspaces") or [])
              if ws.get("workspace_id") not in occupied]
    rows = []
    for a in agents:
        cwd = a.get("cwd") or ""
        cwd_short = (cwd or "?").rstrip("/").split("/")[-1]
        a_type = a.get("agent")
        status = a.get("agent_status") or "unknown"
        rows.append({
            "id": "agent:" + str(a.get("pane_id")),
            "title": ("* " if a.get("focused") else "  ") + cwd_short
                     + (f" <{a_type}>" if a_type else ""),
            "subtitle": status,
            "meta": {"status": status},
        })
    for ws in others:
        status = ws.get("agent_status") or "unknown"
        rows.append({
            "id": "workspace:" + str(ws.get("workspace_id")),
            "title": ("* " if ws.get("focused") else "  ") + str(ws.get("label")),
            "subtitle": status,
            "meta": {"status": status},
        })
    mru = _mru_order()

    def key(row):
        meta = row.get("meta") or {}
        return (str(row.get("title", "")).startswith("* "),
                _STATUS_RANK.get(str(meta.get("status")), 3),
                _mru_index(mru, str(row.get("id"))))

    rows.sort(key=key)
    return rows


def anchor():
    """herdr 没有「当前窗口」的概念：当前项已经由 herdr 自己标在行首。"""
    return None


def records(anchor=None):
    return _rows()


def _normalize(line):
    """只留标题：去掉描述、去掉 focused 星标、去空白（星标轮次之间会变）。"""
    text = (line or "").split(core.COLUMN_SEP, 1)[0].strip()
    return text[2:].strip() if text.startswith("* ") else text


def resolve(selection, session=None):
    rows = _rows()
    selection = (selection or "").rstrip("\n")
    exact = next((r for r in rows
                  if f"{r['title']}{core.COLUMN_SEP}{r['subtitle']}" == selection), None)
    if exact:
        return exact
    want = _normalize(selection)
    hit = next((r for r in rows if _normalize(r["title"]) == want), None)
    if hit:
        return hit
    short = want.split(" <")[0]
    hits = [r for r in rows if _normalize(r["title"]).split(" <")[0] == short]
    return hits[0] if len(hits) == 1 else None


def act_focus(rec, session):
    """跳转委托 notify-jump 的 jump.py：通知跳转与启动器跳转共用同一份 MRU 记录。"""
    sys.path.insert(0, os.path.join(os.path.expanduser("~"), ".config/notify-jump"))
    importlib.import_module("jump").focus(rec["id"])


ACTIONS.update({"focus": act_focus})
"""winmru provider：niri 的窗口 MRU（windows[].focus_timestamp 倒序）。

数据源是合成器自己：每个窗口带「上次获得焦点的时刻」，倒序即 Alt+Tab 顺序，
不需要另外维护焦点历史。选中的动作有三种：focus（跳过去）、move-left / move-right
（把它挪到「按键那一刻的当前窗口」左边或右边）。

payload 搭车方式：窗口 id 写在描述列末尾（`app · #149`）——dmenu 型 launcher 只把
显示文本交回 exec，多一列会被当成描述显示出来，所以 id 必须混在描述里。
"""

import glob
import json
import os
import re
import shutil
import subprocess

import core

PREFIX = "mr"
LABEL = "windows-mru"
GLYPH = "app-window"

ACTIONS = {}

# 同一个选中项能不能用不同按键做不同的事：支持多动作的 launcher 直接照这张表绑
# （回车往右、Shift+回车往左）；noctalia 的 dmenu 一条 entry 只有一个 exec，
# 于是这两条各由一个快捷键带自己的 verb 打开，效果等价。
ALTERNATES = {
    "move-right": {"shift+return": "move-left"},
    "move-left": {"shift+return": "move-right"},
}


def _which(name):
    found = shutil.which(name)
    if found:
        return found
    for c in sorted(glob.glob(f"/etc/profiles/per-user/*/bin/{name}")) + [
              "/run/current-system/sw/bin/" + name,
              os.path.expanduser(f"~/.nix-profile/bin/{name}")]:
        if os.path.exists(c):
            return c
    return None


def _socket():
    socks = sorted(glob.glob("/run/user/*/niri.wayland-*.sock"))
    return socks[-1] if socks and os.path.exists(socks[-1]) else None


def niri(args):
    sock = _socket()
    if not sock:
        core.note("niri socket not found")
        return None
    env = dict(os.environ)
    env["NIRI_SOCKET"] = sock
    return subprocess.run([_which("niri") or "niri", "msg", *args], env=env,
                          capture_output=True, text=True, check=False)


def _json(args):
    r = niri(args)
    if r is None or r.returncode != 0:
        return []
    try:
        out = json.loads(r.stdout)
    except json.JSONDecodeError:
        return []
    return out if isinstance(out, list) else []


def windows():
    wins = _json(["-j", "windows"])
    wins.sort(key=_ts, reverse=True)
    return wins


def workspaces():
    return _json(["-j", "workspaces"])


def _ts(w):
    f = w.get("focus_timestamp") or {}
    return f.get("secs", 0) + f.get("nanos", 0) / 1_000_000_000.0


def _by_id(wins, wid):
    wid = str(wid)
    return next((w for w in wins if str(w.get("id")) == wid), None)


def _col(w):
    pos = ((w or {}).get("layout") or {}).get("pos_in_scrolling_layout")
    return pos[0] if pos else None


def _row(w):
    """要显示的字段：标题（当前项带 "* "）与描述（app · #id）。"""
    return {
        "id": str(w.get("id")),
        "title": w.get("title") or w.get("app_id") or "",
        "subtitle": "{} · #{}".format(w.get("app_id") or "", w.get("id")),
        "meta": {"app_id": w.get("app_id"), "workspace_id": w.get("workspace_id")},
    }


def anchor():
    """「当前窗口」= 焦点窗口；launcher 抢走键盘焦点时没有焦点窗口，退化为 MRU 第一名。"""
    wins = windows()
    if not wins:
        return None
    cur = next((w for w in wins if w.get("is_focused")), wins[0])
    return _row(cur)


def records(anchor):
    """MRU 倒序，当前项排最后并标 "* "——跳到它等于没动作。"""
    wins = windows()
    if not wins:
        return []
    cur_id = (anchor or {}).get("id")
    if cur_id is None:
        cur_id = str((next((w for w in wins if w.get("is_focused")), wins[0])).get("id"))
    rows = []
    current = None
    for w in wins:
        row = _row(w)
        if row["id"] == cur_id:
            current = row
        else:
            rows.append(row)
    if current is not None:
        current["title"] = "* " + current["title"]
        rows.append(current)
    return rows


def resolve(selection, session=None):
    """从回传文本里取回窗口 id：优先描述末尾的 `#<id>`，取不到再按标题匹配。"""
    text = (selection or "").rstrip("\n")
    m = re.search(r"#(\d+)\s*$", text)
    if m:
        return {"id": m.group(1), "title": text.split(core.COLUMN_SEP, 1)[0]}
    head = text.split(core.COLUMN_SEP, 1)[0].strip().lstrip("* ").strip()
    for row in records((session or {}).get("anchor")):
        if row["title"].lstrip("* ").strip() == head:
            return row
    return None


def _output(ws_id):
    return next((ws.get("output") for ws in workspaces() if ws.get("id") == ws_id), None)


def _ws_idx(ws_id):
    return next((ws.get("idx") for ws in workspaces() if ws.get("id") == ws_id), None)


def move(win_id, anchor_id, side, dry=False):
    """把 win_id 挪到 anchor_id 的左边或右边。

    niri 只有「移动焦点列」没有「把某个 id 移到第 N 位」：所有 move-column-* 都作用于
    焦点列，move-column-to-index 也不接受 id。所以先把目标窗口聚焦，再一步步把它推到
    锚点旁边（每步重读位置，不去猜 move-column-to-index 移除自身后索引怎么数；
    交叉时锚点自己的列也会跟着挪，只有重读才知道停在哪）。
    """
    wins = windows()
    m, a = _by_id(wins, win_id), _by_id(wins, anchor_id)
    if m is None or a is None or m is a:
        core.note(f"move: bad ids win={win_id} anchor={anchor_id}")
        return

    # 浮动窗口不在滚动布局里、没有列可挪：要让「挪到旁边」成立，先把它平铺
    floating = bool(m.get("is_floating"))

    if dry:
        mc, ac = _col(m), _col(a)
        print(f"# side={side} target=#{win_id} ws={m.get('workspace_id')} col={mc} "
              f"anchor=#{anchor_id} ws={a.get('workspace_id')} col={ac}")
        if floating:
            print(f"niri action move-window-to-tiling --id {win_id}")
        if m.get("workspace_id") != a.get("workspace_id"):
            print(f"niri action move-window-to-monitor --id {win_id} {_output(a.get('workspace_id'))}")
            print(f"niri action move-window-to-workspace {_ws_idx(a.get('workspace_id'))} "
                  f"--window-id {win_id} --focus false")
        print(f"niri action focus-window --id {win_id}")
        print(f"# 逐步移动目标列直到与锚点相邻（mc == ac±1），每步重读布局")
        print(f"niri action focus-window --id {anchor_id}")
        return

    if floating:
        niri(["action", "move-window-to-tiling", "--id", str(win_id)])

    # 1) 先在屏/工作区层面靠近：跨屏先换屏（落在该屏的活动工作区），再换工作区
    if m.get("workspace_id") != a.get("workspace_id"):
        mo, ao = _output(m.get("workspace_id")), _output(a.get("workspace_id"))
        if mo and ao and mo != ao:
            niri(["action", "move-window-to-monitor", "--id", str(win_id), ao])
        idx = _ws_idx(a.get("workspace_id"))
        if idx is not None:
            niri(["action", "move-window-to-workspace", str(idx),
                  "--window-id", str(win_id), "--focus", "false"])

    # 2) 聚焦目标窗口，把它所在的列推到锚点旁边。
    #    判据是「与锚点相邻」（mc == ac±1），不是某个绝对列号：锚点本身会随着挪动换列，
    #    目标是工作区最左/最右列时更没有对应的列号可用。
    niri(["action", "focus-window", "--id", str(win_id)])
    for _ in range(64):
        cur = windows()
        mc, ac = _col(_by_id(cur, win_id)), _col(_by_id(cur, anchor_id))
        if mc is None or ac is None:
            core.note(f"move: no column for win={win_id} anchor={anchor_id}")
            break
        if mc == ac:
            # 同一列：拆列只能先挪到列尾再 expel，代价比收益大
            core.note(f"move: window {win_id} sits in the anchor's column, no-op")
            break
        if mc == ac + 1 and side == "right":
            break
        if mc == ac - 1 and side == "left":
            break
        if side == "right":
            step = "move-column-left" if mc > ac else "move-column-right"
        else:
            step = "move-column-right" if mc < ac else "move-column-left"
        niri(["action", step])

    # 3) 焦点还回锚点
    niri(["action", "focus-window", "--id", str(anchor_id)])


def act_focus(rec, session):
    niri(["action", "focus-window", "--id", str(rec["id"])])


def act_move(rec, session, side):
    anchor = (session or {}).get("anchor") or {}
    dry = bool((session or {}).get("dry"))
    if not anchor.get("id"):
        core.note("move: session has no anchor (panel opened without picker open)")
        return
    move(rec["id"], anchor["id"], side, dry=dry)


ACTIONS.update({
    "focus": act_focus,
    "move-left": lambda rec, session: act_move(rec, session, "left"),
    "move-right": lambda rec, session: act_move(rec, session, "right"),
})
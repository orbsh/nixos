"""niri IPC 的薄封装：只做 gloss 需要的那几件事。

坐标口径：niri 的浮动窗口位置是「工作区视图内」的逻辑像素，`move-floating-window`
的不带符号数值就是绝对值（带 +/- 才是相对量）。所以读回来的位置可以直接写回配置/
运行态，只有视图滚动余下的零头（亚像素）需要取整。
"""

import json
import os
import shutil
import subprocess
import time


class NiriError(Exception):
    """niri 没在跑，或者它的 IPC 语义变了。"""


def _binary():
    return shutil.which("niri") or "/run/current-system/sw/bin/niri"


def _msg(*args):
    try:
        done = subprocess.run([_binary(), "msg", *args], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise NiriError(f"调不动 niri：{exc}") from exc
    if done.returncode != 0:
        raise NiriError(f"niri msg {' '.join(args)} 失败：{done.stderr.strip()}")
    return done.stdout


def windows():
    return json.loads(_msg("--json", "windows"))


def workspaces():
    return json.loads(_msg("--json", "workspaces"))


def outputs():
    return json.loads(_msg("--json", "outputs"))


def action(name, *args):
    _msg("action", name, *args)


def _tree_pids():
    """ppid -> [pid]，用来认领不是直接子进程的窗口（有的终端会 fork/转交）。"""
    children = {}
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            with open(f"/proc/{entry}/stat", "rb") as handle:
                stat = handle.read().decode("utf-8", "replace")
        except OSError:
            continue
        # comm 里可能有空格和括号，ppid 在最后一个 ')' 之后第二个字段
        fields = stat.rsplit(")", 1)[-1].split()
        if len(fields) > 1:
            children.setdefault(int(fields[1]), []).append(int(entry))
    return children


def _descendants(root):
    children = _tree_pids()
    seen, queue = set(), [root]
    while queue:
        pid = queue.pop()
        if pid in seen:
            continue
        seen.add(pid)
        queue.extend(children.get(pid, []))
    return seen


def wait_window(app_id, pid, timeout):
    """等第一个 app_id 匹配或进程归属匹配的窗口出现；超时返回 None。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        known = windows()
        for window in known:
            if window.get("app_id") == app_id:
                return window
        pids = _descendants(pid)
        for window in known:
            if window.get("pid") in pids:
                return window
        time.sleep(0.1)
    return None


def find(app_id):
    """已经开着的那扇窗（同一 app_id 的第一个），没有则 None。"""
    for window in windows():
        if window.get("app_id") == app_id:
            return window
    return None


def lookup(window_id):
    """窗口还在就返回它的描述，没了返回 None。

    不能只靠位置判断存活：拖动过程中 tile_pos_in_workspace_view 会短暂为 null。
    """
    for window in windows():
        if window.get("id") == window_id:
            return window
    return None


def view_position(window):
    """窗口在（工作区视图内的）位置，取不到返回 None。"""
    spot = window.get("layout", {}).get("tile_pos_in_workspace_view")
    if not spot:
        return None
    return (int(round(spot[0])), int(round(spot[1])))


def tile_size(window):
    """窗口 tile 的逻辑尺寸（浮窗就是窗口尺寸），取不到返回 None。"""
    size = window.get("layout", {}).get("tile_size")
    if not size:
        return None
    return (int(round(size[0])), int(round(size[1])))


def screen_size(window):
    """窗口所在屏幕的逻辑尺寸；工作区／输出查不到返回 None。"""
    workspace = next((w for w in workspaces() if w.get("id") == window.get("workspace_id")), None)
    if workspace is None:
        return None
    output = outputs().get(workspace.get("output"))
    logical = output.get("logical") if output else None
    if not logical:
        return None
    return (int(round(logical["width"])), int(round(logical["height"])))


def _observe(window_id):
    """(窗口描述, 视图内位置)。窗口没了窗口描述为 None。"""
    window = lookup(window_id)
    if window is None:
        return None, None
    return window, view_position(window)


def _converge(window_id, satisfied, timeout):
    """轮询到 satisfied 成立（或超时），返回最后一次观测。"""
    deadline = time.monotonic() + timeout
    window, spot = _observe(window_id)
    while time.monotonic() < deadline:
        if window is None or satisfied(window, spot):
            return window, spot
        time.sleep(0.05)
        window, spot = _observe(window_id)
    return window, spot


def place(window_id, width, height, position, timeout=4.0):
    """摆到浮动层、定尺寸、定位置，返回落定后观测到的位置。

    「设完就算数」在 niri 上不成立：客户端首次提交之前，浮动窗口的位置仍然是
    niri 自己的默认摆法，此刻的 move-floating-window 会被随后的摆放盖掉。
    所以每一步都等观测值跟上，位置最多重试到超时。
    """
    wid = str(window_id)
    action("move-window-to-floating", "--id", wid)
    _converge(window_id, lambda w, s: bool(w.get("is_floating")), timeout)

    # width/height 为 None = 用客户端自己定的尺寸（gloss 让终端按内容算格数，
    # 这里再用像素盖一遍就是那个"下面一大片黑边"的来源）。
    if width is not None and height is not None:
        action("set-window-width", "--id", wid, str(int(width)))
        action("set-window-height", "--id", wid, str(int(height)))
        _converge(
            window_id,
            lambda w, s: [int(round(v)) for v in w["layout"]["tile_size"]] == [int(width), int(height)],
            timeout,
        )

    if not position:
        return _observe(window_id)[1]

    want_x, want_y = int(position[0]), int(position[1])
    deadline = time.monotonic() + timeout
    while True:
        action("move-floating-window", "--id", wid, "-x", str(want_x), "-y", str(want_y))
        window, spot = _converge(
            window_id,
            lambda w, s: s is not None and abs(s[0] - want_x) <= 2 and abs(s[1] - want_y) <= 2,
            0.5,
        )
        if window is None:
            return None
        if spot is not None and abs(spot[0] - want_x) <= 2 and abs(spot[1] - want_y) <= 2:
            return spot
        if time.monotonic() >= deadline:
            return spot


def focus(window_id):
    action("focus-window", "--id", str(window_id))

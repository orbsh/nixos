#!/usr/bin/env python3
# Noctalia 启动器 provider：herdr agent/workspace 菜单
# 由 modules/desktop/assets/elephant/scripts/{herdr.py,herdr-focus.py} 迁移（walker 时代），
# 行为等价：agents 在前、未被 agent 占用的 workspace 补在后，状态分组 + MRU 排序，
# 回车先提 Ghostty 窗口再让 herdr focus 对应 pane / workspace。
#
# 用法:
#   herdr.py list                # 每个候选一行 "title\t<desc>"（Noctalia 用 TAB 切标题/描述）
#   herdr.py focus "<raw_line>"  # 激活：把 NOCTALIA 传回的原样行解析回 value 再跳转
#
# 为什么 focus 要回查而不是直接读 value：Noctalia 的 dmenu provider 只把「原样行」交给
# exec，行里多一列 value 会被当成描述显示出来。所以这里重跑一次 list，用 (title, desc)
# 精确匹配出 value —— 数据源相同，只要菜单没关就必然命中。
# 仅用 Python 标准库；外部依赖 herdr 命令。
import concurrent.futures
import glob
import importlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time

sys.path.insert(0, os.path.join(os.path.expanduser("~"), ".config/notify-jump"))

MRU_DB = os.path.join(os.environ.get("XDG_CACHE_HOME",
                                     os.path.expanduser("~/.cache")),
                      "herdr-menu", "mru.db")

# 状态分组：done 最前（干完了、等你），其次 blocked（等你操作），再次 working，
# 空闲与未知垫底。组内按 MRU —— 先看「谁在等我」，再看「最近在哪儿」。
_STATUS_RANK = {"done": 0, "blocked": 1, "working": 2}


def _which(name):
    """定位外部命令。

    launcher 的 exec 走 `/bin/sh -lc`，登录 shell 的 PATH 不一定含 home-manager
    的 profile（herdr/niri 都在 /etc/profiles/per-user/<user>/bin），所以 which 落空时
    再按常见 profile 路径找一遍 —— 否则 list 正常、focus 静默失败。
    """
    found = shutil.which(name)
    if found:
        return found
    # 登录 shell 的 PATH 里 home-manager 的 profile 可能带空的 $USER（/etc/profiles/per-user//bin），
    # 所以这里直接按目录 glob，不依赖 USER 变量。
    cands = sorted(glob.glob(f"/etc/profiles/per-user/*/bin/{name}"))
    cands += [f"/run/current-system/sw/bin/{name}",
              os.path.expanduser(f"~/.nix-profile/bin/{name}")]
    for c in cands:
        if os.path.exists(c):
            return c
    return None


def _run_herdr(*args):
    herdr = _which("herdr")
    if not herdr:
        return None
    out = subprocess.run([herdr, *args], capture_output=True, text=True)
    if out.returncode != 0:
        return None
    try:
        return json.loads(out.stdout)
    except json.JSONDecodeError:
        return None


def git_status(path):
    """短 git 状态：'分支 ↓1↑1+1-2~3' / '分支' / ''（非 git 目录）。

    符号：↓ 落后 upstream、↑ 领先 upstream、+ 暂存新增、- 暂存删除、
    ~ 暂存修改；N 为计数。

    只起一个 git：porcelain v2 的 `--branch` 把分支名与 ahead/behind 一起给出，
    以前是 `status` + `branch --show-current` 两次启动，八行就是十六个子进程。
    """
    git = _which("git")
    if not git or not path:
        return ""
    try:
        r = subprocess.run([git, "-C", path, "status", "--porcelain=v2", "--branch"],
                           capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return ""
    if r.returncode != 0:
        return ""
    branch = ""
    counts = {"↓": 0, "↑": 0, "+": 0, "-": 0, "~": 0}
    for line in r.stdout.splitlines():
        if line.startswith("# branch.head "):
            head = line[len("# branch.head "):].strip()
            branch = "" if head == "(detached)" else head
            continue
        if line.startswith("# branch.ab "):
            m = re.match(r"# branch\.ab \+(\d+) -(\d+)", line)
            if m:
                counts["↑"] += int(m.group(1))
                counts["↓"] += int(m.group(2))
            continue
        if line.startswith("#"):
            continue
        if line.startswith("? "):  # 未跟踪：v1 里是 ?? ，原来记在 X 列（+）
            counts["+"] += 1
            continue
        if line[:2] not in ("1 ", "2 ", "u "):
            continue
        fields = line.split(" ", 2)
        if len(fields) < 2 or len(fields[1]) != 2:
            continue
        x, y = fields[1][0], fields[1][1]  # X=暂存区状态，Y=工作区状态
        if x in "A?":
            counts["+"] += 1
        elif x == "D":
            counts["-"] += 1
        elif x in "MRT":
            counts["~"] += 1
        if y == "A":
            counts["+"] += 1
        elif y == "D":
            counts["-"] += 1
        elif y in "MRT":
            counts["~"] += 1
    symbols = "".join(f"{k}{v}" for k, v in counts.items() if v)
    return f"{branch} {symbols}".strip()


def _git_statuses(paths):
    """path → 短 git 状态；同一路径只查一次，多条并发跑。

    串行时每个仓库约 6ms，八个候选就是 46ms；并发后是其中最慢的一个。
    """
    uniq = [p for p in dict.fromkeys(paths) if p]
    if not uniq:
        return {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, len(uniq))) as pool:
        return dict(zip(uniq, pool.map(git_status, uniq)))


def _snapshot():
    """agents / workspaces / panes 一次取回。

    以前是 `herdr agent list` + `herdr workspace list` + `herdr pane list` 三次：
    herdr 是 exec 到 python 的壳，每次冷启动 ~75ms，三次就把 235ms 花在同一份
    运行时状态上。`herdr api snapshot` 一次给全（实测 81ms）。
    """
    data = _run_herdr("api", "snapshot")
    if data is None:
        return None
    snap = (data.get("result") or {}).get("snapshot")
    return snap if isinstance(snap, dict) else None


def _pane_cwd_map(panes):
    """workspace_id → 首个 pane 的 cwd（无 agent 的 workspace 只能从 pane 反查）。"""
    cwd_map = {}
    for p in panes or []:
        ws = p.get("workspace_id")
        cwd = p.get("cwd")
        if ws and cwd and ws not in cwd_map:
            cwd_map[ws] = cwd
    return cwd_map


def _ws_cwd(ws, cwd_map):
    return cwd_map.get(ws.get("workspace_id")) or ws.get("label")


def _mru_order():
    """value → MRU 序号（最近使用的最小）。库缺失/损坏返回空表，全部垫底。"""
    try:
        conn = sqlite3.connect(f"file:{MRU_DB}?mode=ro", uri=True)
        rows = conn.execute("SELECT value, ts FROM mru").fetchall()
        conn.close()
    except sqlite3.Error:
        return {}
    return {value: i for i, (value, _ts) in
            enumerate(sorted(rows, key=lambda r: -r[1]))}


def _rows():
    """(title, desc, value, status) 全量候选，已排序；过滤交给启动器自己。"""
    snap = _snapshot()
    if snap is None:
        return []
    agents = snap.get("agents") or []
    occupied = {a.get("workspace_id") for a in agents if a.get("workspace_id")}
    cwd_map = _pane_cwd_map(snap.get("panes") or [])
    others = [ws for ws in (snap.get("workspaces") or [])
              if ws.get("workspace_id") not in occupied]
    # git 状态是这里唯一还要起子进程的东西：先收齐目录，一次并发查完。
    git_of = _git_statuses([a.get("cwd") or "" for a in agents]
                           + [_ws_cwd(ws, cwd_map) or "" for ws in others])
    rows = []
    for a in agents:
        cwd = a.get("cwd") or ""
        cwd_short = (cwd or "?").rstrip("/").split("/")[-1]
        mark = "* " if a.get("focused") else "  "
        a_type = a.get("agent")
        text = f"{mark}{cwd_short}" + (f" <{a_type}>" if a_type else "")
        sub = " -- ".join(s for s in [a.get("agent_status") or "unknown",
                                      git_of.get(cwd, "")] if s)
        rows.append((text, sub, f"agent:{a.get('pane_id')}",
                     a.get("agent_status") or "unknown"))
    for ws in others:
        status = ws.get("agent_status") or "unknown"
        sub = " -- ".join(s for s in [status,
                                      git_of.get(_ws_cwd(ws, cwd_map) or "", "")]
                          if s)
        mark = "* " if ws.get("focused") else "  "
        rows.append((f"{mark}{ws['label']}", sub,
                     f"workspace:{ws['workspace_id']}", status))
    mru = _mru_order()
    # 排序：当前项（* 开头）永远排最后——它已经在屏幕上，跳到它等于没动作；
    # 其余先按状态分组（done → blocked → working → 其余），组内按 MRU（最近跳过的
    # 在前）。agent 行的 MRU 取「pane 自身」与「所属 workspace」两者里更新的一次 ——
    # 直接跳 workspace 时记的是 workspace:<ws>，不这样取会看不见排序变化。
    rows.sort(key=lambda r: (r[0].startswith("* "),
                             _STATUS_RANK.get(r[3], 3),
                             _mru_index(mru, r[2])))
    return rows


def _mru_index(mru, value):
    """value 的 MRU 序号；agent:<ws>:<pane> 同时看 workspace:<ws>，取更靠前的。"""
    idx = mru.get(value)
    if value.startswith("agent:"):
        ws = "workspace:" + value.split(":")[1]
        other = mru.get(ws)
        if other is not None and (idx is None or other < idx):
            idx = other
    return idx if idx is not None else len(mru)


def _q(text):
    """exec 里 {selection} 被单引号包住（Noctalia 5.6 的替换是纯文本，不加引号），
    标题里的 ' 会把引号闭合，换成同形的 ’（U+2019）保持可读。"""
    return text.replace("'", "\u2019")


def do_list():
    for text, sub, _value, _status in _rows():
        print(f"{_q(text)}\t{_q(sub)}")


def _line_of(row):
    return f"{row[0]}\t{row[1]}"


LOG = os.path.join(os.path.dirname(MRU_DB), "focus.log")


def _log(msg):
    """调试用：启动器 exec 传进来的原文不可见，落一份到 ~/.cache/herdr-menu/focus.log。"""
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, "a") as f:
            f.write(f"{time.strftime('%F %T')} {msg}\n")
    except OSError:
        pass


def _normalize(line):
    """选中行 → 只留标题部分：去掉 TAB 后的描述、去掉 focused 星标、去空白。

    轮次之间星标会变（本次选中项下次就是 "* " 开头），所以兜底匹配必须在归一化后做。
    """
    text = line.split("\t")[0].strip()
    if text.startswith("* "):
        text = text[2:]
    return text.strip()


def do_focus(selection):
    selection = selection.rstrip("\n")
    rows = _rows()
    _log(f"selection={selection!r} path={os.environ.get('PATH', '')} herdr={_which('herdr')}")
    cands = [(r[2], _normalize(r[0])) for r in rows]
    # 1) 原样命中（描述列未被动过时最准）
    value = next((r[2] for r in rows if _line_of(r) == selection), None)
    # 2) 只比标题（星标/描述差异都不影响）
    if value is None:
        want = _normalize(selection)
        value = next((v for v, t in cands if t == want), None)
        # 3) 再退一步：只看目录短名（去掉 <agent> 段），唯一命中才认
        if value is None:
            short = want.split(" <")[0]
            hits = [v for v, t in cands if t.split(" <")[0] == short]
            if len(hits) == 1:
                value = hits[0]
    _log(f"resolved={value} rows={[t for _v, t in cands]}")
    if value is None:
        return
    ok = _focus(value)
    _log(f"focus ok={ok}")


def do_goto(value):
    """按 value（agent:<pane_id> / workspace:<ws_id>）直接跳转，给 Luau provider 用。"""
    _focus(value)


def _focus(value):
    """跳转委托 jump.py：通知跳转与启动器跳转必须是同一份实现（MRU 由 provider 记）。

    延迟导入：jump.py 连带拉进 subprocess/selectors/fcntl（约 24ms），
    list 根本用不到它，而 list 是每次开面板都要付的那一份。
    """
    importlib.import_module("jump").focus(value)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "list"
    if cmd == "list":
        do_list()
    elif cmd == "focus" and len(sys.argv) > 2:
        do_focus(sys.argv[2])
    elif cmd == "goto" and len(sys.argv) > 2:
        do_goto(sys.argv[2])
    else:
        sys.exit('usage: herdr.py list | focus "<raw_line>" | goto <agent:|workspace:id>')
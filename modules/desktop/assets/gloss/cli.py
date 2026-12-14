#!/usr/bin/env python3
"""gloss —— 浮动便签窗口。

把「数据来源」的文本（默认剪贴板最近一条）放进一个可拖动的浮动小窗里编辑（默认 nvim），
退出时按「保存去处」写回（默认剪贴板）。窗口几何由本脚本摆：niri 只在开窗时把它置为
浮动，尺寸/位置从配置来，位置默认沿用上次关闭时的位置。

再按一次快捷键时，已经开着的那个窗口直接聚焦，不会叠出第二个。
"""

import fcntl
import os
import subprocess
import sys
import time
import unicodedata
from pathlib import Path
from urllib.parse import unquote, urlparse

import config
import niri

APPEAR_TIMEOUT = 15.0  # 等窗口出现的天花板（秒）
TRACK_INTERVAL = 0.5   # 记位置的轮询间隔：拖动后关窗，最后位置要能记下来


def notify(message):
    """出错时的告知：优先桌面通知（快捷键启动没有终端可看），退回 stderr。"""
    for command in (["notify-send", "--app-name=gloss", "gloss", message],):
        try:
            subprocess.run(command, check=True, capture_output=True, timeout=5)
            return
        except (OSError, subprocess.SubprocessError):
            pass
    print(f"gloss: {message}", file=sys.stderr)


def read_source(command):
    """跑数据来源命令。取不到就当空文本——空便签本身也是合法用法。"""
    if not command.strip():
        return ""
    try:
        done = subprocess.run(["sh", "-c", command], capture_output=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    if done.returncode != 0:
        return ""
    return done.stdout.decode("utf-8", "replace")


def cells(text):
    """显示宽度：CJK 全角按两格算，和终端的排版一致。"""
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in text)


def display_rows(text, columns):
    """按列宽算折行后的行数——窗口高度就取这个，别留黑边。"""
    rows = 0
    for line in (text or "").split("\n"):
        rows += max(1, -(-cells(line) // columns))
    return max(1, rows)


def terminal_argv(cfg, lines):
    """把 {columns}/{lines} 填成实际格数；窗口尺寸因此由内容决定，不是固定像素。"""
    fill = {"columns": str(cfg.columns), "lines": str(lines)}
    return [part.replace("{columns}", fill["columns"]).replace("{lines}", fill["lines"])
            for part in cfg.terminal]


def file_paths(command):
    """剪贴板里是文件时，wl-paste 给的是 text/uri-list：一行一个 file:// URI。

    这不是文本内容——所以走 shell 分支而不是编辑器分支。
    """
    paths = []
    for raw in read_source(command).splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("file://"):
            paths.append(unquote(urlparse(line).path))
        elif line.startswith("/"):
            paths.append(line)
    return paths


def shell_init(paths):
    """给交互 shell 的第一个表达式：直接定义变量；定义不了的那一侧由环境变量兜底。"""
    def quote(path):
        return '"' + path.replace("\\", "\\\\").replace('"', '\\"') + '"'

    if len(paths) == 1:
        return f"let file = {quote(paths[0])}"
    return "let files = [" + " ".join(quote(p) for p in paths) + "]"


def write_back(target, buffer_path):
    text = buffer_path.read_text()
    if target == "clipboard":
        try:
            subprocess.run(["wl-copy"], input=text.encode(), check=False, timeout=10)
        except (OSError, subprocess.TimeoutExpired) as exc:
            notify(f"写剪贴板失败：{exc}")
        return
    destination = Path(os.path.expanduser(target))
    if destination.is_dir():
        destination = destination / f"gloss-{time.strftime('%Y%m%d-%H%M%S')}.txt"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(text)


def track(window_id, fallback):
    """窗口还活着就隔一会儿记一次位置；真关掉了返回最后见到的位置。"""
    last = fallback
    while True:
        window = niri.lookup(window_id)
        if window is None:
            return last
        spot = niri.view_position(window)
        if spot is not None:
            last = spot
        time.sleep(TRACK_INTERVAL)


def run(cfg, state_dir):
    """两条分支：剪贴板是「文本」→ 编辑器；是「文件」→ 直接开会话把路径交出去。"""
    paths = file_paths(cfg.source_files)
    buffer_path = state_dir / "buffer.md"      # .md：nvim 按 markdown 打开
    fit = lambda rows: max(cfg.min_lines, min(cfg.max_lines, rows))
    if paths:
        lines = fit(12)                        # 交互 shell：默认 12 行
        argv = terminal_argv(cfg, lines) + cfg.shell + ["-e", shell_init(paths)]
        env = dict(os.environ, GLOSS_FILES="\n".join(paths),
                   GLOSS_FILE=paths[0] if len(paths) == 1 else "")
    else:
        text = read_source(cfg.source)
        buffer_path.write_text(text)
        lines = fit(display_rows(text, cfg.columns))
        argv = terminal_argv(cfg, lines) + cfg.editor + [str(buffer_path)]
        env = dict(os.environ)

    try:
        # 尺寸交给终端的 {columns}/{lines}：niri 只负责置浮动与摆位置，别用像素盖掉。
        editor = subprocess.Popen(argv, cwd=str(state_dir), env=env, start_new_session=True)
    except OSError as exc:
        notify(f"起不来（{' '.join(argv)}）：{exc}")
        return 1

    window = niri.wait_window(cfg.app_id, editor.pid, APPEAR_TIMEOUT)
    if window is None:
        notify(f"窗口没出现：检查 terminal/editor 配置（{' '.join(argv)}）")
        return 1

    window_id = window["id"]
    wanted = cfg.position or config.read_state()
    position = niri.place(window_id, None, None, wanted) or wanted

    final = track(window_id, position)
    if not paths:                              # 文件分支不改剪贴板：只是借它传路径
        write_back(cfg.target, buffer_path)
    if final is not None:
        config.write_state(final)
    return 0


def main():
    try:
        cfg = config.load()
        state_dir = config.state_dir()
        lock = os.open(state_dir / "lock", os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            first = True
        except BlockingIOError:
            first = False  # 另一把正在开窗/盯着窗口

        # 已经开着一个就把它拉到眼前，别再叠一个。进程可能已经早退（窗口是它拉起的，
        # 活得比它长），所以窗口本身就是判据，锁只是串行化开局。
        existing = niri.find(cfg.app_id)
        if existing is not None:
            niri.focus(existing["id"])
            return 0
        if not first:
            return 0
        return run(cfg, state_dir)
    except (config.ConfigError, niri.NiriError) as exc:
        notify(str(exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())

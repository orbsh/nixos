#!/usr/bin/env python3
"""gloss —— 浮动小窗：把「剪贴板里的东西」丢进按内容选中的工具里改。

来源分两层：
  · 剪贴板里是「文件」（text/uri-list，文件管理器复制出来的就是这个）→ 开 shell
    （默认 nu），路径装进 $clip（列表，单个也是 ["…"]）；
  · 直接复制的内容 → 看头部字节：图片进图片编辑器（默认 satty：框选/箭头/文字/模糊/
    裁剪，Ctrl+C 回剪贴板），文本进文本编辑器（默认 nvim），认不出来的内容本身也装进
    $clip 交给 shell。

命令行给路径（`gloss 路径…`）走「文件」那条：交给 shell，不在编辑器里开。

窗口几何由本脚本摆：niri 只在开窗时把它置为浮动，尺寸/位置从配置来，位置默认沿用
上次关闭时的位置——三类窗口（编辑文本 / 编辑图片 / shell）各记各的位置，互不相干。
再按一次快捷键：窗口没聚焦就聚焦；已经聚焦就按屏幕中线对称跳到下一处（垂直/水平
中线交替，先跨哪条由配置定），不会叠出第二个。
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
SNIFF_BYTES = 65536    # 判类型只看这么多


def notify(message):
    """出错时的告知：优先桌面通知（快捷键启动没有终端可看），退回 stderr。"""
    for command in (["notify-send", "--app-name=gloss", "gloss", message],):
        try:
            subprocess.run(command, check=True, capture_output=True, timeout=5)
            return
        except (OSError, subprocess.SubprocessError):
            pass
    print(f"gloss: {message}", file=sys.stderr)


# ── 类型判定（只看头部） ──────────────────────────────────────────────────────

def image_kind(head):
    """头部是位图 → (MIME, 扩展名)，否则 None。

    只收 gdk-pixbuf 能读的形状（satty 走它）：png/jpeg/gif/bmp/tiff/webp/ico，
    外加 heif/avif。SVG 是文本，交给 nvim——批注一个矢量图不是这里要干的事。
    """
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return ("image/png", "png")
    if head.startswith(b"\xff\xd8\xff"):
        return ("image/jpeg", "jpg")
    if head.startswith(b"GIF87a") or head.startswith(b"GIF89a"):
        return ("image/gif", "gif")
    if head.startswith(b"II*\x00") or head.startswith(b"MM\x00*"):
        return ("image/tiff", "tif")
    # BMP 的 "BM" 太短，连带上文件头里恒为 0 的保留字段一起认
    if head.startswith(b"BM") and head[6:10] == b"\x00\x00\x00\x00":
        return ("image/bmp", "bmp")
    if head.startswith(b"\x00\x00\x01\x00"):
        return ("image/x-icon", "ico")
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return ("image/webp", "webp")
    if head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand in (b"heic", b"heix", b"hevc", b"heim", b"heis", b"mif1", b"msf1"):
            return ("image/heic", "heic")
        if brand in (b"avif", b"avis"):
            return ("image/avif", "avif")
    return None


def looks_like_text(sample):
    """能按 UTF-8 解码且没有 NUL 就当文本。

    截断在末字节的多字节字符是正常现象（只读了一段），不能据此判成二进制。
    """
    if b"\x00" in sample:
        return False
    try:
        sample.decode("utf-8")
    except UnicodeDecodeError as exc:
        return exc.reason == "unexpected end of data" and exc.start >= len(sample) - 4
    return True


# ── 数据来源 ────────────────────────────────────────────────────────────────

def read_bytes_command(command):
    """跑数据来源命令，拿原始字节（取不到就是空）。"""
    if not command.strip():
        return b""
    try:
        done = subprocess.run(["sh", "-c", command], capture_output=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return b""
    return done.stdout if done.returncode == 0 else b""


def read_source(command):
    """同上的文本版。取不到就当空文本——空便签本身也是合法用法。"""
    return read_bytes_command(command).decode("utf-8", "replace")


def file_paths(command):
    """剪贴板里是文件时，wl-paste 给的是 text/uri-list：一行一个 file:// URI。

    这不是文本内容——所以走文件分支而不是编辑器分支。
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


def clipboard_types(cfg):
    """剪贴板里现在有哪些 MIME（空 = 没东西可取）。"""
    return [line.strip() for line in read_source(cfg.source_types).splitlines() if line.strip()]


def read_bytes(cfg, mime):
    """按 MIME 取剪贴板原始字节；取不到（没这个类型）返回空。"""
    argv = [part.replace("{type}", mime) for part in cfg.source_type]
    try:
        done = subprocess.run(argv, capture_output=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return b""
    return done.stdout if done.returncode == 0 else b""


def clipboard_content(cfg, state_dir):
    """剪贴板里「直接复制的内容」（不是文件路径）：读一份，按头部判类型。

    图片 → ("image", 落盘的路径)；文本 → ("text", 文本)；其余 → ("other", 落盘的原始
    内容路径)，内容由 shell 分支装进 $clip。空剪贴板 → (None, "")。
    """
    types = clipboard_types(cfg)

    # 1) 图片按 MIME 挑：截图给的就是 image/png。图片优先于文本——浏览器里复制图片时
    #    同一个剪贴板往往还带一份 text/html。
    for mime in cfg.image_types:
        if mime in types:
            data = read_bytes(cfg, mime)
            kind = image_kind(data[:SNIFF_BYTES]) if data else None
            if kind is not None:
                return "image", stash(state_dir, kind[1], data)

    # 2) 其余读一份默认内容（wl-paste 自己挑 text/*，连 charset 变体一起兜），按头部判。
    data = read_bytes_command(cfg.source)
    if data:
        return judge(state_dir, data)

    # 3) 文本都取不出来：把剪贴板给的类型原样读一份（可能是不在 image-types 里的图）。
    for mime in types:
        data = read_bytes(cfg, mime)
        if data:
            return judge(state_dir, data)
    return None, ""


def judge(state_dir, data):
    """按头部字节定类：图片 / 文本 / 其余（其余落盘，内容进 $clip）。"""
    kind = image_kind(data[:SNIFF_BYTES])
    if kind is not None:
        return "image", stash(state_dir, kind[1], data)
    if looks_like_text(data):
        return "text", data.decode("utf-8", "replace")
    return "other", stash(state_dir, "bin", data)


def stash(state_dir, extension, data):
    """剪贴板内容落成运行态目录里的文件；图片分支拿它当输入。"""
    target = state_dir / f"clipboard.{extension}"
    target.write_bytes(data)
    return target


def shell_init(cfg, paths, content=None):
    """给交互 shell 的第一个表达式：要交出去的东西都装进一个变量（默认 clip）。

    文件是路径列表——单个也包成 ["…"]，取值时不用分情况；认不出来的内容是内容本身
    （open 的结果：二进制就是 binary，文本就是 string）。什么都没交就返回空串。
    """
    def quote(path):
        return '"' + path.replace("\\", "\\\\").replace('"', '\\"') + '"'

    name = cfg.shell_variable
    if content is not None:
        return f"let {name} = (open {quote(str(content))})"
    if paths:
        return f"let {name} = [" + " ".join(quote(p) for p in paths) + "]"
    return ""


# ── 排版 ────────────────────────────────────────────────────────────────────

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


def fit_lines(cfg, rows):
    return max(cfg.min_lines, min(cfg.max_lines, rows))


# ── 三个分支 ────────────────────────────────────────────────────────────────

def spawn(argv, cwd):
    try:
        return subprocess.Popen(argv, cwd=str(cwd), start_new_session=True)
    except OSError as exc:
        notify(f"起不来（{' '.join(argv)}）：{exc}")
        return None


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


def watch(cfg, argv, proc, kind, wanted):
    """等窗口出现 → 置浮动摆位置 → 盯到关窗 → 记下位置。窗口没出现返回 None（已提示）。"""
    window = niri.wait_window(cfg.app_id, proc.pid, APPEAR_TIMEOUT)
    if window is None:
        notify(f"窗口没出现：检查配置（{' '.join(argv)}）")
        return None

    window_id = window["id"]
    # 尺寸交给程序自己（终端按内容算格数、satty 按图片算），niri 只负责浮动与位置。
    position = niri.place(window_id, None, None, wanted) or wanted
    # 先记下「这扇窗是我开的」：下次按快捷键时它还在就聚焦/换位，别叠第二个。
    config.write_state(kind, position, (window_id, window.get("app_id") or ""), cfg.centerline)
    config.write_state(kind, track(window_id, position) or position)
    return 0


def other_centerline(axis):
    return "horizontal" if axis == "vertical" else "vertical"


def reflected(position, size, screen, axis):
    """跨屏幕中线的对称位置：垂直中线镜像 x（左右跳），水平中线镜像 y（上下跳）。"""
    x, y = position
    width, height = size
    screen_width, screen_height = screen
    if axis == "vertical":
        return (screen_width - x - width, y)
    return (x, screen_height - y - height)


def jump(cfg, window, kind):
    """已聚焦时再按激活键：对称跳跃换位避开遮挡。

    镜像结果不变（窗口中心正好在该中线上）时跳过这条中线，少做一次无用移动；
    两条都穿过窗口中心（屏幕正中心）照常跳，只是不动。判据只看镜像结果，窗口多大、
    是否跨过中线都不影响。
    """
    position = niri.view_position(window)
    size = niri.tile_size(window)
    screen = niri.screen_size(window)
    if position is None or size is None or screen is None:
        return 0
    _, _, centerline = config.read_state().get(kind, (None, None, None))
    axis = centerline or cfg.centerline
    target = reflected(position, size, screen, axis)
    if target == position:
        axis = other_centerline(axis)
        target = reflected(position, size, screen, axis)
    landed = niri.place(window["id"], None, None, target)
    if kind is not None:  # 认不出是哪类窗（运行态丢了）就不写，关窗时跟踪的那份会记
        config.write_state(kind, landed or target, (window["id"], window.get("app_id") or ""),
                           other_centerline(axis))
    return 0


def annotated_path(cfg, image_path):
    """批注结果的默认落点：输入同目录、同名加 -annotated，扩展名由 image-format 定。"""
    return image_path.with_name(f"{image_path.stem}-annotated.{cfg.image_format}")


def image_argv(cfg, image_path, output_path):
    """image-editor 模板：{file}/{output} 替换；模板里没写 {file} 就把路径追加在末尾。"""
    argv, has_file = [], False
    for part in cfg.image_editor:
        if "{file}" in part:
            has_file = True
        argv.append(part.replace("{file}", str(image_path)).replace("{output}", str(output_path)))
    if not has_file:
        argv.append(str(image_path))
    return argv


def resize_output(cfg, output_path):
    """image-resize 有值、编辑结果又确实落盘了，就按它重采样（ImageMagick 语法：50% / 1600x900）。

    编辑器自己不做缩放（satty 只能裁剪），所以这一步只能落在结果文件上；只按 Ctrl+C
    回剪贴板、没存盘的，自然也就没得缩。
    """
    if not cfg.image_resize or not output_path.exists():
        return
    try:
        done = subprocess.run(["magick", str(output_path), "-resize", cfg.image_resize,
                               str(output_path)], capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as exc:
        notify(f"缩放出错：{exc}")
        return
    if done.returncode != 0:
        notify(f"缩放出错：{done.stderr.strip() or f'magick 退出码 {done.returncode}'}")


def edit_image(cfg, state_dir, image_path, wanted):
    """图片：交给 image-editor 批注（同样摆成浮动窗口）。"""
    output = annotated_path(cfg, image_path)
    argv = image_argv(cfg, image_path, output)
    proc = spawn(argv, state_dir)
    if proc is None or watch(cfg, argv, proc, "image", wanted) is None:
        return 1
    resize_output(cfg, output)
    return 0


def edit_text(cfg, state_dir, text, wanted):
    """直接复制来的文本：写进 buffer，退出时按 target 写回。"""
    buffer_path = state_dir / "buffer.md"          # .md：nvim 按 markdown 打开
    buffer_path.write_text(text)
    argv = terminal_argv(cfg, fit_lines(cfg, display_rows(text, cfg.columns))) + cfg.editor + [str(buffer_path)]
    proc = spawn(argv, state_dir)
    if proc is None or watch(cfg, argv, proc, "text", wanted) is None:
        return 1
    write_back(cfg.target, buffer_path)
    return 0


def open_shell(cfg, state_dir, paths, wanted, content=None):
    """文件路径（或认不出来的内容）装进 $clip；都没给就是一把空会话。"""
    init = shell_init(cfg, paths, content)
    argv = terminal_argv(cfg, fit_lines(cfg, 12)) + cfg.shell
    if init:
        argv += ["-e", init]
    proc = spawn(argv, state_dir)
    if proc is None or watch(cfg, argv, proc, "shell", wanted) is None:
        return 1
    return 0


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


def wanted_position(cfg, slots, kind):
    """这次要摆的位置：配置里写死的优先，否则沿用这一类窗口上次关闭时的位置。"""
    if cfg.position is not None:
        return cfg.position
    return slots.get(kind, (None, None, None))[0]


def run(cfg, state_dir, paths, slots):
    """分派：文件（命令行路径，或剪贴板里的 text/uri-list）→ shell；直接复制的内容
    按头部判——图片 → 批注，文本 → 编辑器，认不出来的 → shell 的 $clip。"""
    if not paths:
        paths = file_paths(cfg.source_files)
    if paths:
        return open_shell(cfg, state_dir, paths, wanted_position(cfg, slots, "shell"))

    kind, payload = clipboard_content(cfg, state_dir)
    if kind == "image":
        return edit_image(cfg, state_dir, Path(payload), wanted_position(cfg, slots, "image"))
    if kind == "text":
        return edit_text(cfg, state_dir, payload, wanted_position(cfg, slots, "text"))
    if kind == "other":
        return open_shell(cfg, state_dir, [], wanted_position(cfg, slots, "shell"), content=payload)
    return edit_text(cfg, state_dir, "", wanted_position(cfg, slots, "text"))  # 空剪贴板：给张空便签


def live_window(cfg, slots):
    """已经开着的那扇 gloss 窗（连同它属于哪类）。两条线索：app-id 相同的窗口，
    和各类记下的那扇窗（图片分支的 app-id 是编辑器自己的，只能靠 id 认）。"""
    existing = niri.find(cfg.app_id)
    if existing is None:
        for kind, (_, window, _) in slots.items():
            if window is None:
                continue
            found = niri.lookup(window[0])
            if found is not None and found.get("app_id") == window[1]:
                return found, kind
        return None, None
    kind = next((name for name, (_, window, _) in slots.items()
                 if window is not None and window[0] == existing["id"]), None)
    return existing, kind


def main():
    try:
        cfg = config.load()
        state_dir = config.state_dir()
        paths = [os.path.abspath(os.path.expanduser(arg)) for arg in sys.argv[1:]]
        slots = config.read_state()
        lock = os.open(state_dir / "lock", os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            first = True
        except BlockingIOError:
            first = False  # 另一把正在开窗/盯着窗口

        # 已经开着一个：没聚焦就拉到眼前，已经聚焦就对称换位。进程可能已经早退
        # （窗口是它拉起的，活得比它长），所以窗口本身就是判据，锁只是串行化开局。
        # 指定了路径则照办——那是一次明确的「给我开这个」。
        if not paths:
            existing, kind = live_window(cfg, slots)
            if existing is not None:
                if existing.get("is_focused"):
                    return jump(cfg, existing, kind)
                niri.focus(existing["id"])
                return 0
        if not first:
            return 0
        return run(cfg, state_dir, paths, slots)
    except (config.ConfigError, niri.NiriError) as exc:
        notify(str(exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())

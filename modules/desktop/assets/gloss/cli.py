#!/usr/bin/env python3
"""gloss —— 浮动小窗：把「一份东西」丢进按内容类型选中的工具里改。

来源：命令行给的路径（`gloss a.png b.txt`）优先；没给就看剪贴板——先试
text/uri-list（文件管理器复制出来的是这个），再试 image/*（niri 内置截图给的是一张
image/png），都没有才当文本。

类型只看头部字节，不看扩展名：
  图片   → image-editor（默认 satty：框选/箭头/文字/模糊/裁剪，Ctrl+C 回剪贴板）
  文本   → editor（默认 nvim）；来源是文件就改文件本身
  其余   → shell（默认 nu），内容预先装进 $file_content

窗口几何由本脚本摆：niri 只在开窗时把它置为浮动，尺寸/位置从配置来，位置默认沿用
上次关闭时的位置。再按一次快捷键时，已经开着的那个窗口直接聚焦，不会叠出第二个。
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
MEASURE_BYTES = 262144 # 算窗口高度只读这么多：几万行的大文件不必整个吞进内存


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


def classify(path):
    """("image/*", 扩展名) / ("text", None) / ("other", None)。

    读不了（不存在、没权限）按文本处理：nvim 打开一个不存在的路径正是「新建」。
    """
    try:
        with open(path, "rb") as handle:
            head = handle.read(SNIFF_BYTES)
    except OSError:
        return ("text", None)
    if not head:
        return ("text", None)
    kind = image_kind(head)
    if kind is not None:
        return kind
    return ("text", None) if looks_like_text(head) else ("other", None)


# ── 数据来源 ────────────────────────────────────────────────────────────────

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


def read_prefix(path, limit=MEASURE_BYTES):
    """算窗口高度用的前缀；读不了就当空。"""
    try:
        with open(path, "rb") as handle:
            return handle.read(limit).decode("utf-8", "replace")
    except OSError:
        return ""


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


def clipboard_image(cfg, state_dir):
    """剪贴板里的图片落成临时文件，返回路径；没有图片返回 None。

    niri 内置截图把结果同时放进剪贴板和 screenshot-path，所以「截图后按 Mod+Q」
    拿到的就是这张图。按 image-types 顺序逐个试——wl-paste 对没有的类型直接失败。
    """
    for mime in cfg.image_types:
        argv = [part.replace("{type}", mime) for part in cfg.source_image]
        try:
            done = subprocess.run(argv, capture_output=True, timeout=15)
        except (OSError, subprocess.TimeoutExpired):
            return None
        if done.returncode != 0 or not done.stdout:
            continue
        kind = image_kind(done.stdout[:SNIFF_BYTES])
        if kind is None:            # 声称是图片、内容却不是：当没有
            continue
        target = state_dir / f"clipboard.{kind[1]}"
        target.write_bytes(done.stdout)
        return target
    return None


def shell_init(paths):
    """给交互 shell 的第一个表达式：路径与内容都先装好。

    nushell 的变量名不允许带 `-`，所以口头说的 $file-content 落地成 $file_content。
    """
    def quote(path):
        return '"' + path.replace("\\", "\\\\").replace('"', '\\"') + '"'

    if len(paths) == 1:
        return f"let file = {quote(paths[0])}\nlet file_content = (open $file)"
    return ("let files = [" + " ".join(quote(p) for p in paths) + "]\n"
            "let file_content = ($files | each {|p| open $p })")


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

def spawn(argv, cwd, env=None):
    try:
        return subprocess.Popen(argv, cwd=str(cwd), env=dict(env or os.environ),
                                start_new_session=True)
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


def watch(cfg, argv, proc, wanted):
    """等窗口出现 → 置浮动摆位置 → 盯到关窗 → 记下位置。窗口没出现返回 None（已提示）。"""
    window = niri.wait_window(cfg.app_id, proc.pid, APPEAR_TIMEOUT)
    if window is None:
        notify(f"窗口没出现：检查配置（{' '.join(argv)}）")
        return None

    window_id = window["id"]
    # 尺寸交给程序自己（终端按内容算格数、satty 按图片算），niri 只负责浮动与位置。
    position = niri.place(window_id, None, None, wanted) or wanted
    # 先记下「这扇窗是我开的」：下次按快捷键时它还在就聚焦，别叠第二个。
    config.write_state(position, (window_id, window.get("app_id") or ""))
    config.write_state(track(window_id, position) or position)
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
    if proc is None or watch(cfg, argv, proc, wanted) is None:
        return 1
    resize_output(cfg, output)
    return 0


def edit_text(cfg, state_dir, paths, wanted):
    """文本：来源是文件就改文件本身（编辑器自己落盘），否则改 buffer 再写回。"""
    if paths:
        targets = [str(p) for p in paths]
        text = read_prefix(targets[0])
        buffer_path = None
    else:
        text = read_source(cfg.source)
        buffer_path = state_dir / "buffer.md"      # .md：nvim 按 markdown 打开
        buffer_path.write_text(text)
        targets = [str(buffer_path)]

    argv = terminal_argv(cfg, fit_lines(cfg, display_rows(text, cfg.columns))) + cfg.editor + targets
    proc = spawn(argv, state_dir)
    if proc is None or watch(cfg, argv, proc, wanted) is None:
        return 1
    if buffer_path is not None:
        write_back(cfg.target, buffer_path)
    return 0


def open_shell(cfg, state_dir, paths, wanted):
    """其余二进制：开会话把路径和内容交出去（内容在 $file、$file_content 里）。"""
    argv = terminal_argv(cfg, fit_lines(cfg, 12)) + cfg.shell + ["-e", shell_init(paths)]
    env = dict(os.environ, GLOSS_FILES="\n".join(paths),
               GLOSS_FILE=paths[0] if len(paths) == 1 else "")
    proc = spawn(argv, state_dir, env)
    if proc is None or watch(cfg, argv, proc, wanted) is None:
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


def run(cfg, state_dir, paths, wanted):
    """按类型分派：图片 → 批注，文本 → 编辑器，其余 → shell。"""
    if paths:
        mime, _ = classify(paths[0])
        if mime.startswith("image/"):
            if len(paths) > 1:
                notify(f"只打开第一张：{paths[0]}")
            return edit_image(cfg, state_dir, Path(paths[0]), wanted)
        if mime == "text":
            return edit_text(cfg, state_dir, [Path(p) for p in paths], wanted)
        return open_shell(cfg, state_dir, paths, wanted)

    image = clipboard_image(cfg, state_dir)
    if image is not None:
        return edit_image(cfg, state_dir, image, wanted)
    return edit_text(cfg, state_dir, [], wanted)


def main():
    try:
        cfg = config.load()
        state_dir = config.state_dir()
        paths = [os.path.abspath(os.path.expanduser(arg)) for arg in sys.argv[1:]]
        saved_position, recorded = config.read_state()
        wanted = cfg.position or saved_position
        lock = os.open(state_dir / "lock", os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            first = True
        except BlockingIOError:
            first = False  # 另一把正在开窗/盯着窗口

        # 已经开着一个就把它拉到眼前，别再叠一个。两条线索：app-id 相同的窗口，
        # 和上次记下的那扇窗（图片分支的 app-id 是编辑器自己的，只能靠 id 认）。
        # 进程可能已经早退（窗口是它拉起的，活得比它长），所以窗口本身就是判据，
        # 锁只是串行化开局。指定了路径则照办——那是一次明确的「给我开这个」。
        if not paths:
            existing = niri.find(cfg.app_id)
            if existing is not None:
                niri.focus(existing["id"])
                return 0
            if recorded is not None:
                window = niri.lookup(recorded[0])
                if window is not None and window.get("app_id") == recorded[1]:
                    niri.focus(recorded[0])
                    return 0
        if not first:
            return 0
        return run(cfg, state_dir, paths, wanted)
    except (config.ConfigError, niri.NiriError) as exc:
        notify(str(exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())

"""gloss 的配置与运行态。

配置：~/.config/gloss/config.kdl（本仓生成，硬件无关的那部分只有用户自己会改）
运行态：$XDG_STATE_HOME/gloss/state.kdl（按窗口类型分开记：各自的上次位置 + 当前窗口
id + 下次换位跨哪条中线，自动生成）

配置写错要立刻炸：一个被静默忽略的键，等于用户以为自己改了行为而其实没有。
"""

import os
import re
import shlex
from dataclasses import dataclass
from pathlib import Path

import kdl

KNOWN_KEYS = ("app-id editor terminal source source-files source-types source-type "
              "image-types image-editor image-format image-resize shell shell-variable "
              "target size position centerline")

# 开窗的三类：编辑文本、编辑图片、shell。运行态里的位置按这个分开记。
TYPES = ("text", "image", "shell")

DEFAULTS = {
    "app-id": "gloss",
    "editor": "nvim",
    # {columns} / {lines} 按内容算出来再替换：窗口正好是这些格，不留黑边。
    "terminal": "alacritty --class={app-id} -o window.dimensions.columns={columns} "
                "-o window.dimensions.lines={lines} -e",
    "source": "wl-paste --no-newline",
    # 剪贴板里是「文件」时 wl-paste 只给 text/uri-list，两者要分开取。
    "source-files": "wl-paste --no-newline --type text/uri-list",
    # 剪贴板里有哪些 MIME（一行一个）。下面一条按 MIME 取内容时，先在它里面挑。
    "source-types": "wl-paste --list-types",
    # 按 MIME 取剪贴板内容：{type} 换成 MIME。图片与「认不出来的内容」都走它。
    "source-type": "wl-paste --type {type}",
    "image-types": "image/png image/jpeg image/webp image/gif",
    # 图片编辑器。{file} 是输入，{output} 是批注结果的默认落点；没写 {file} 时路径追加在末尾。
    "image-editor": "satty --copy-command wl-copy --filename {file} --output-filename {output}",
    # 结果扩展名（png/jpg/…）：格式由扩展名决定，编辑器跟着它写。
    "image-format": "png",
    # 存盘后按这个规格重采样（ImageMagick 语法：50% / 1600x900）。留空 = 不动。
    "image-resize": "",
    "shell": "nu",
    # 交给 shell 的那个变量名（$clip）。
    "shell-variable": "clip",
    "target": "clipboard",
    # (columns, max-lines)：宽度由列数决定（像素随字体），高度按内容行数向上取整。
    "size": (86, 12, 40),
    "position": None,
    # 已聚焦时再按快捷键换位，先跨哪条中线：vertical（左右对称）/ horizontal（上下对称）。
    "centerline": "vertical",
}


class ConfigError(Exception):
    """配置有问题，消息直接给人看。"""


@dataclass(frozen=True)
class Config:
    app_id: str
    editor: list
    terminal: list          # {app-id} 已替换；{columns}/{lines} 留给 cli 按内容填
    source: str
    source_files: str
    source_types: str
    source_type: list       # {type} 还留着，由 cli 按 MIME 逐个填
    image_types: list
    image_editor: list
    image_format: str
    image_resize: str
    shell: list
    shell_variable: str
    target: str
    columns: int
    min_lines: int
    max_lines: int
    position: tuple | None
    centerline: str


def _string(node, path):
    if len(node.args) != 1 or not isinstance(node.args[0], str):
        raise ConfigError(f"{path}: 「{node.name}」需要一个字符串参数")
    return node.args[0]


def _number(node, path):
    if len(node.args) != 1 or isinstance(node.args[0], bool) or not isinstance(node.args[0], (int, float)):
        raise ConfigError(f"{path}: 「{node.name}」需要一个数字")
    return int(round(node.args[0]))


def _fields(node, keys, path):
    """把子块读成 {键: 数字}，多写少写都算错。"""
    if node.args:
        raise ConfigError(f"{path}: 「{node.name}」不该带参数，只放子项")
    read = {}
    for child in node.nodes:
        if child.name not in keys:
            raise ConfigError(f"{path}: 「{node.name}」里没有「{child.name}」（可用：{' '.join(keys)}）")
        read[child.name] = _number(child, path)
    missing = [k for k in keys if k not in read]
    if missing:
        raise ConfigError(f"{path}: 「{node.name}」缺 {', '.join(missing)}")
    return read


def _read(values, doc, path):
    for node in doc.nodes:
        if node.name in ("app-id", "editor", "terminal", "source", "source-files",
                         "source-types", "source-type", "image-types", "image-editor",
                         "image-format", "image-resize", "shell", "shell-variable",
                         "target", "centerline"):
            values[node.name] = _string(node, path)
        elif node.name == "size":
            size = _fields(node, ("columns", "min-lines", "max-lines"), path)
            values["size"] = (size["columns"], size["min-lines"], size["max-lines"])
        elif node.name == "position":
            pos = _fields(node, ("x", "y"), path)
            values["position"] = (pos["x"], pos["y"])
        else:
            raise ConfigError(f"{path}: 未知配置项「{node.name}」（可用：{KNOWN_KEYS}）")


def default_config_path():
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "gloss" / "config.kdl"


def load(path=None):
    config_path = Path(path or os.environ.get("GLOSS_CONFIG") or default_config_path())
    values: dict = dict(DEFAULTS)
    if config_path.exists():
        try:
            doc = kdl.parse(config_path.read_text())
        except kdl.errors.ParseError as exc:
            raise ConfigError(f"{config_path}: KDL 解析失败：{exc}") from exc
        _read(values, doc, config_path)

    app_id = values["app-id"]
    if not app_id:
        raise ConfigError(f"{config_path}: app-id 不能为空")
    columns, min_lines, max_lines = values["size"]
    if columns <= 0 or min_lines <= 0 or max_lines < min_lines:
        raise ConfigError(f"{config_path}: size 要正数，且 max-lines ≥ min-lines")
    image_format = values["image-format"].strip().lower().lstrip(".")
    if not image_format.isalnum():
        raise ConfigError(f"{config_path}: image-format 要写扩展名（png / jpg / webp …）")
    if not values["image-editor"].strip():
        raise ConfigError(f"{config_path}: image-editor 不能为空")
    shell_variable = values["shell-variable"].strip()
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", shell_variable):
        raise ConfigError(
            f"{config_path}: shell-variable 要是个合法变量名（字母/数字/下划线，不能带 `-`）"
        )
    centerline = values["centerline"].strip().lower()
    if centerline not in ("vertical", "horizontal"):
        raise ConfigError(f"{config_path}: centerline 只能是 vertical 或 horizontal")
    return Config(
        app_id=app_id,
        editor=shlex.split(values["editor"]),
        terminal=[part.replace("{app-id}", app_id) for part in shlex.split(values["terminal"])],
        source=values["source"],
        source_files=values["source-files"],
        source_types=values["source-types"],
        source_type=shlex.split(values["source-type"]),
        image_types=values["image-types"].split(),
        image_editor=shlex.split(values["image-editor"]),
        image_format=image_format,
        image_resize=values["image-resize"].strip(),
        shell=shlex.split(values["shell"]),
        shell_variable=shell_variable,
        target=values["target"],
        columns=columns,
        min_lines=min_lines,
        max_lines=max_lines,
        position=values["position"],
        centerline=centerline,
    )


def _kdl_string(text):
    """写回 KDL 的字符串：引号和反斜杠转义。"""
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def state_dir():
    base = (
        os.environ.get("GLOSS_STATE_HOME")
        or os.environ.get("XDG_STATE_HOME")
        or str(Path.home() / ".local" / "state")
    )
    path = Path(base) / "gloss"
    path.mkdir(parents=True, exist_ok=True)
    return path


def read_state():
    """上次的现场：{类型: (窗口位置, (窗口 id, app_id), 下次换位跨哪条中线)}，类型见 TYPES。

    各类窗口各记各的：编辑文本与编辑图片的位置互不相干。记窗口 id 是为了「再按一次
    快捷键聚焦那扇窗」——图片分支的窗口 app-id 是编辑器自己的（satty 不是 gloss），
    只按 app-id 认不出来。id 会被会话复用，所以连 app-id 一起比对。缺失/损坏一律当没有。
    """
    path = state_dir() / "state.kdl"
    slots = {}
    if path.exists():
        try:
            doc = kdl.parse(path.read_text())
        except (kdl.errors.ParseError, OSError):
            return {}
        for node in doc.nodes:
            if node.name not in TYPES:
                continue
            position = None
            window = None
            centerline = None
            for child in node.nodes:
                if child.name == "position":
                    found = {c.name: c.args[0] for c in child.nodes if c.args}
                    if "x" in found and "y" in found:
                        position = (int(round(found["x"])), int(round(found["y"])))
                elif child.name == "window" and len(child.args) == 2:
                    window = (int(child.args[0]), str(child.args[1]))
                elif child.name == "centerline" and len(child.args) == 1:
                    axis = str(child.args[0])
                    if axis in ("vertical", "horizontal"):
                        centerline = axis
            slots[node.name] = (position, window, centerline)
    return slots


def write_state(kind, position=None, window=None, centerline=None):
    """改写某一类的现场（其余各类原样保留）：窗口位置、「哪扇窗是我开的」和下次换位跨哪条中线。"""
    slots = read_state()
    slots[kind] = (position, window, centerline)
    lines = ["// gloss 运行态（自动生成，勿手改）"]
    for name in TYPES:
        spot, win, axis = slots.get(name, (None, None, None))
        if spot is None and win is None and axis is None:
            continue
        lines.append(f"{name} {{")
        if win is not None:
            lines.append(f"    window {int(win[0])} {_kdl_string(win[1])}")
        if spot is not None:
            lines += [
                "    position {",
                f"        x {int(spot[0])}",
                f"        y {int(spot[1])}",
                "    }",
            ]
        if axis is not None:
            lines.append(f"    centerline {_kdl_string(axis)}")
        lines.append("}")
    target = state_dir() / "state.kdl"
    scratch = target.with_name("state.kdl.tmp")
    scratch.write_text("\n".join(lines) + "\n")
    scratch.replace(target)

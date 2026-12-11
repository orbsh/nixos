"""noctalia 适配器：dmenu 型 provider（外置激活）。

它给的两件东西决定了这层的形状：
  command  跑一次拿到行，行是「标题<TAB>描述」纯文本，没有 id、没有图标字段
           （第三列不会被隐藏，会被当成描述显示出来）；
  exec     选中后单独起一个进程，只把「显示文本」交回来，{selection} 是纯文本替换、
           不加引号——所以模板自己写单引号，标题里的 ' 必须换成同形的 ’ 免得闭合引号。
一条 entry 只有一个 exec，所以同一个选中项无法按不同按键做不同的事：
CAPABILITIES.multi_action = False，ALTERNATES 由快捷键各带一个 verb 打开来代替。
"""

import glob
import os
import shutil
import subprocess

import core

NAME = "noctalia"
ACTIVATION = "external"

# 一条 dmenu entry 只有一个 exec，同一个选中项无法按不同按键做不同的事。
# 这里的 ALTERNATES 用不上：两个方向各由一个快捷键带自己的 verb 打开。
MULTI_ACTION = False
KEYS = {}

RUN = "~/.config/picker/run"


def _which(name):
    found = shutil.which(name)
    if found:
        return found
    for c in sorted(glob.glob(f"/etc/profiles/per-user/*/bin/{name}")) + [
              f"/run/current-system/sw/bin/{name}",
              os.path.expanduser(f"~/.nix-profile/bin/{name}")]:
        if os.path.exists(c):
            return c
    return None


def _quote(text):
    """{selection} 由模板里的单引号包住：标题里的 ' 会把引号闭合，换成同形 ’ 保可读。"""
    return (text or "").replace("'", "\u2019")


def render(records):
    return "\n".join("{}\t{}".format(_quote(r.get("title", "")), _quote(r.get("subtitle", "")))
                     for r in records)


def open_picker(prefix):
    argv = [_which("noctalia") or "noctalia", "msg", "panel-open", "launcher", "/" + prefix]
    out = subprocess.run(argv, capture_output=True, text=True, check=False)
    if out.returncode != 0:
        core.note(f"panel-open failed: {out.stderr.strip()}")


def stanza(name, prefix, label, glyph):
    """外置激活要在 noctalia 自己的配置里写的一段（`picker config` 打印它，防手抄漂移）。"""
    lines = [
        f"[shell.launcher.dmenu.entry.{name}]",
        'command = "' + RUN + " list " + name + '"',
        'exec    = "' + RUN + " act " + name + " '{selection}'" + '"',
        'prefix  = "' + prefix + '"',
        'label   = "' + label + '"',
        'glyph   = "' + glyph + '"',
        "global  = false",
    ]
    return "\n".join(lines)
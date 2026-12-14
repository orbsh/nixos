"""noctalia 适配器：把条目交给 `noctalia dmenu`，选择从 stdout 回来（inline 激活）。

为什么不用 `[shell.launcher.dmenu.entry]`：那条通道的 `exec` 只拿回一行**显示文本**，
而且是被原样拼进 `/bin/sh -lc` 的（空格拆参数、行首 `#` 把命令尾巴当注释吞掉），于是
只能把整行编码成一个 shell 词再还原——绕一圈还只是为了让 shell 别误解。

`noctalia dmenu` 没有这个问题：stdin 进条目、面板显示（就是启动器那个面板）、选中项从
stdout 原样回来。列表在本进程手里，选择按**行号索引**对回条目（cli 里做的事），所以
标题里是空格、引号、`#`、`|` 都无所谓，一个字节都不用改。

代价与边界：
  - 一个激活入口：dmenu 没有自定义键，多动作靠快捷键各带一个 verb 打开（ALTERNATES 用不上）。
  - 面板顺序 = 我们给的顺序（实测 6 条原样）；一旦输入文字，宿主会按模糊分重排，但
    回来的仍是某一条的原文，索引照样对得上。
"""

import glob
import os
import shutil
import subprocess
import time

import core

NAME = "noctalia"
ACTIVATION = "inline"

# `noctalia dmenu` 只有一个激活入口（回车），没有自定义键。
MULTI_ACTION = False
KEYS = {}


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


def render(records):
    """一行一个条目：标题 + 分隔符 + 描述。只是显示文本，回传后按行号对回记录。"""
    return "\n".join(core.COLUMN_SEP.join((r.get("title") or "", r.get("subtitle") or ""))
                     for r in records)


def pick(prefix, rows):
    """跑一次 `noctalia dmenu`，返回 (选中的行, None)；取消返回 (None, None)。

    面板由它自己打开，所以没有 "open_picker" 那一步：`picker open <provider> <verb>`
    记完会话就直接进这里。
    """
    argv = [_which("noctalia") or "noctalia", "dmenu", "-p", "/" + prefix]
    started = time.monotonic()
    out = subprocess.run(argv, input=rows, capture_output=True, text=True, check=False)
    elapsed = (time.monotonic() - started) * 1000
    if out.returncode != 0:
        # 取消（Esc / 点空白）也是非 0，所以要把"立刻退出"和"用户关掉"分开记：
        # 前者是面板没起来（常见原因：上一个 dmenu 会话还挂着），后者才正常。
        core.note(f"dmenu rc={out.returncode} in {elapsed:.0f}ms stderr={out.stderr.strip()!r}")
        if elapsed < 500:
            core.note("dmenu 立刻退出：面板没起来（上一个 dmenu 会话没清掉？）")
        return None, None
    line = out.stdout.rstrip("\n")
    return (line, None) if line else (None, None)

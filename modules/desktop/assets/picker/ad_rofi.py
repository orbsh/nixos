"""rofi 适配器骨架：inline 激活 + 多动作。

写它是为了证明接缝在哪：换 launcher 只换这个文件，领域与驱动一行不改。三处差异：
  - 显示：rofi 整行都是文本，没有 tab 分列，所以把描述拼在后面（用 " — " 隔开）；
  - 激活：选择从同一进程的 stdout 回来，不需要一段写进配置的 exec；
  - 多动作：rofi 用 -kb-custom-1 这类自定义键，按下时以退出码（10、11…）区分，
    所以同一个选中项可以不按键做不同的事——ALTERNATES 在这里才真正用得上。

未在本机验证（机器上没有 rofi）；先留着，换 launcher 时按它改。
"""

import subprocess

NAME = "rofi"
ACTIVATION = "inline"

# 同一个选中项能不能按不同按键做不同的事；KEYS 是「按键名 -> 退出码」。
# rofi 的约定：0 是回车，10/11/12 依次对应 kb-custom-1/2/3。
MULTI_ACTION = True
KEYS = {"return": 0, "shift+return": 10}


def render(records):
    out = []
    for r in records:
        sub = r.get("subtitle") or ""
        out.append(f"{r.get('title', '')} — {sub}" if sub else r.get("title", ""))
    return "\n".join(out)


def pick(prefix, rows):
    """跑一次 rofi，返回 (选中的行, 按键名)；取消返回 (None, None)。"""
    argv = ["rofi", "-dmenu", "-p", prefix, "-kb-custom-1", "Shift+Return",
            "-format", "s"]
    out = subprocess.run(argv, input=rows, capture_output=True, text=True, check=False)
    key = next((k for k, code in KEYS.items() if code == out.returncode), None)
    if key is None:
        return None, None
    return out.stdout.rstrip("\n"), key


def stanza(name, prefix, label, glyph):
    """inline 型没有配置片段可写；快捷键直接 spawn `picker open <provider> <verb>`。"""
    return f"# {name}: inline activation, no launcher config needed (bind `picker open {name} <verb>`)"
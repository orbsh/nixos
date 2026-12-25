#!/usr/bin/env python3
"""跳转核心：niri 窗口，以及分发给各工具自己的内部跳转。

核心只认 niri 和「用默认工具打开文件」。`window:<id>` 由它直接 focus-window；
`open:<path>` 由它用 xdg-open 打开（报告、文档类通知的点击动作）；其它形状的
目标（herdr 的 agent:/workspace:，将来的 zellij/tmux 会话……）全部交给
~/.config/notify-jump/providers/*.py，一个文件一个工具，按文件名顺序问，第一个
命中即用：

    resolve_env(env) -> target | None   从环境认出「这条通知来自我这里」
    focus(target)    -> bool            执行内部跳转

目标解析顺序：显式 JUMP_TARGET → 各 provider 的 resolve_env → 进程祖先链找窗口
（见 lib.ancestry_window）。全都没有就返回 None：通知照发，只是点击不承诺跳转。

命令行：
    jump.py latest                      跳到还没点过的通知，一条一条往回
    jump.py window:97 | agent:w1:p3 | workspace:w1
"""
import importlib.util
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.expanduser("~/.config/notify-jump"))
import lib  # noqa: E402

PROVIDER_DIR = os.path.join(os.path.expanduser("~"), ".config/notify-jump/providers")

_providers = None


def providers():
    """加载 providers/*.py（首次调用时缓存；加新工具后重启 notify-jumpd 生效）。"""
    global _providers
    if _providers is not None:
        return _providers
    loaded = []
    try:
        names = sorted(n for n in os.listdir(PROVIDER_DIR)
                       if n.endswith(".py") and not n.startswith("_"))
    except OSError:
        names = []
    for name in names:
        path = os.path.join(PROVIDER_DIR, name)
        try:
            spec = importlib.util.spec_from_file_location("notify_provider_" + name[:-3], path)
            if spec is None or spec.loader is None:
                continue
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
        except Exception:  # 坏的 provider 不该拖垮核心
            continue
        if hasattr(module, "focus"):
            loaded.append(module)
    _providers = loaded
    return loaded


def resolve(env=None):
    """这条通知该跳到哪。"""
    env = os.environ if env is None else env
    target = env.get("JUMP_TARGET")
    if target:
        return target
    for module in providers():
        try:
            found = module.resolve_env(env)
        except Exception:
            found = None
        if found:
            return found
    return lib.ancestry_window()


def focus(target):
    """按目标跳转。返回是否有人接住。"""
    if not target:
        return False
    kind, _, rest = target.partition(":")
    if kind == "window":
        if not rest:
            return False
        lib.niri_action("focus-window", "--id", rest)
        return True
    if kind == "open":
        # 用默认应用打开一个本地文件（如构建报告）：xdg-open 按 mimetypes 分派，
        # 本机 text/markdown 归 skiff。异步起子进程，不卡 notify-jumpd 的主循环。
        if not rest or not os.path.exists(rest):
            return False
        opener = lib.which("xdg-open") or "xdg-open"
        try:
            subprocess.Popen([opener, rest], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
        except OSError:
            return False
        return True
    for module in providers():
        try:
            if module.focus(target):
                return True
        except Exception:
            continue
    return False


def main(argv):
    if not argv:
        sys.exit("usage: jump.py latest | window:<id> | <provider target>")
    if argv[0] != "latest":
        focus(argv[0])
        return 0
    entry = lib.take_pending()  # 出栈：点过的不再出现，于是能一条一条往回点
    if entry is None:
        return 0
    notif_id, target = entry
    jumped = focus(target)
    # 键盘补点没有「点击」这个语义，通知守护进程不会自己收走 toast：跳完顺手关掉。
    if jumped:
        lib.close_notification(notif_id)
        lib.forget(notif_id)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
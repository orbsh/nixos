#!/usr/bin/env python3
"""跳转核心：niri 窗口，以及分发给各工具自己的内部跳转。

核心只认 niri。`window:<id>` 由它直接 focus-window；其它形状的目标（herdr 的
agent:/workspace:，将来的 zellij/tmux 会话……）全部交给
~/.config/notify-jump/providers/*.py，一个文件一个工具，按文件名顺序问，第一个
命中即用：

    resolve_env(env) -> target | None   从环境认出「这条通知来自我这里」
    focus(target)    -> bool            执行内部跳转

目标解析顺序：显式 JUMP_TARGET → 各 provider 的 resolve_env → 进程祖先链找窗口
（见 lib.ancestry_window）。全都没有就返回 None：通知照发，只是点击不承诺跳转。

命令行：
    jump.py latest                      跳到最近一条通知的发起处
    jump.py window:97 | agent:w1:p3 | workspace:w1
"""
import importlib.util
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.expanduser("~/.config/notify-jump"))
import lib  # noqa: E402

PROVIDER_DIR = os.path.join(os.path.expanduser("~"), ".config/notify-jump/providers")
CACHE = os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"),
                     "notify-jump")
LATEST_JSON = os.path.join(CACHE, "latest.json")
LATEST_MAX_AGE_S = 600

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
    for module in providers():
        try:
            if module.focus(target):
                return True
        except Exception:
            continue
    return False


def reap(targets):
    """问每个 provider：这些还挂在屏幕上的通知里，哪些的目标已经不再是当初那个状态。

    provider 可选实现 `reap(targets) -> [target]`（例如 herdr 的「等你操作」提示，在
    agent 重新开始干活后就没意义了）。核心只负责把结果转成 CloseNotification。
    """
    stale = []
    for module in providers():
        fn = getattr(module, "reap", None)
        if fn is None:
            continue
        try:
            stale.extend(fn(list(targets)) or [])
        except Exception:  # 一个 provider 出错不影响其它
            continue
    return stale


def record_latest(target, notif_id=None):
    """登记最近一条可跳转通知的目标和通知 id（键盘触发读它，跳完顺手关掉）。"""
    if not target:
        return
    try:
        os.makedirs(CACHE, exist_ok=True)
        tmp = LATEST_JSON + ".tmp"
        entry = {"target": target, "ts": time.time()}
        if notif_id:
            entry["id"] = int(notif_id)
        with open(tmp, "w") as handle:
            json.dump(entry, handle)
        os.replace(tmp, LATEST_JSON)
    except OSError:
        pass


def latest_entry(max_age=LATEST_MAX_AGE_S):
    try:
        with open(LATEST_JSON) as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return None
    try:
        age = time.time() - float(data.get("ts") or 0)
    except (TypeError, ValueError):
        return None
    if age > max_age or not data.get("target"):
        return None
    return data


def latest_target(max_age=LATEST_MAX_AGE_S):
    entry = latest_entry(max_age)
    return entry.get("target") if entry else None


def main(argv):
    if not argv:
        sys.exit("usage: jump.py latest | window:<id> | <provider target>")
    entry = latest_entry() if argv[0] == "latest" else None
    target = entry.get("target") if entry else argv[0]
    jumped = focus(target)
    # 键盘补点没有「点击」这个语义，通知守护进程不会自己收走 toast：跳完顺手关掉。
    if jumped and entry:
        lib.close_notification(entry.get("id"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
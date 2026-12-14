"""picker 的公共类型、会话记录与注册表。

两层分工（换 launcher 只动适配器）：

  领域 provider（lk_*.py，一个数据源一个文件）
      PREFIX / LABEL / GLYPH       它希望被哪些前缀唤起（前缀只是名字，不含 "/"）
      anchor()                     按键那一刻的「当前项」；open 时记进会话
      records(anchor)              条目从哪来
      resolve(selection, session)  把 launcher 回传的那行文本还原成条目
                                   launcher 只回传「显示文本」，payload 怎么搭这趟车
                                   是领域的事：winmru 把 id 写进描述列（app · #149），
                                   herdr 重跑一次 list 用标题回查。
      ACTIONS                      verb -> fn(record, session)
      ALTERNATES                   可选：verb -> {按键名: 另一个 verb}。
                                   单动作 launcher 会忽略它（各 verb 各绑一个快捷键），
                                   支持多按键的 launcher 直接把同一个选中项分给不同动作。

  适配器（ad_*.py，一个 launcher 一个文件）
      NAME
      ACTIVATION                   "external"：它跑独立的进程来激活，需要一段写进自己配置的 exec
                                   （exec 只回传显示文本、还得过 shell，见 ad_noctalia 的说明）
      ACTIVATION                   "inline"：选择从同一进程的 stdout 回来，驱动器按行号把选择
                                   对回记录——没有 shell，也就没有转义/payload 解析
      MULTI_ACTION / KEYS          同一个选中项能不能按不同按键做不同的事（KEYS: 按键名 -> 拿什么识别）
      render(records)              条目怎么显示（一行一个，列用 core.COLUMN_SEP 拼）
      open_picker(prefix)          怎么按前缀打开（external）
      pick(prefix, rows)           怎么在同进程里拿选择（inline）
      stanza(...)                  要写进它自己配置的那一段

驱动器（cli.py）只做拼接与会话记录，不含领域知识，也不含 launcher 词汇。
"""

import importlib
import json
import os
import time

CACHE_DIR = os.path.join(
    os.environ.get("XDG_CACHE_HOME", os.path.expanduser("~/.cache")), "picker")
SESSION_PATH = os.path.join(CACHE_DIR, "session.json")

# 会话的有效期：面板被 Esc 关掉时没有回调，记录会留在盘上。没有这条 TTL，几分钟后
# 手动开 /mr 回车会把「当时记下的 verb」当成本次意图（比如把窗口挪走）。
SESSION_TTL = 180.0

PROVIDER_NAMES = ["winmru", "herdr"]
ADAPTER_NAMES = ["noctalia", "rofi"]

# 条目行的列分隔符。这一行既是「显示文本」又是「回传的 payload」（dmenu 型 launcher
# 不给别的通道），所以它是适配器与 provider 之间的协议，写在一处，别各写各的。
COLUMN_SEP = " · "


def provider(name):
    if name not in PROVIDER_NAMES:
        raise SystemExit(f"picker: unknown provider {name!r}; have: {', '.join(PROVIDER_NAMES)}")
    return importlib.import_module("lk_" + name)


def adapter(name):
    if name not in ADAPTER_NAMES:
        raise SystemExit(f"picker: unknown adapter {name!r}; have: {', '.join(ADAPTER_NAMES)}")
    return importlib.import_module("ad_" + name)


def write_session(data):
    os.makedirs(CACHE_DIR, exist_ok=True)
    data = dict(data, ts=time.time())
    with open(SESSION_PATH, "w") as f:
        json.dump(data, f, ensure_ascii=False)


def read_session():
    try:
        with open(SESSION_PATH) as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    ts = data.get("ts")
    if not isinstance(ts, (int, float)) or time.time() - ts > SESSION_TTL:
        return {}
    return data


def clear_session():
    try:
        os.unlink(SESSION_PATH)
    except OSError:
        pass


def note(msg):
    """诊断信息落在会话目录旁；launcher 派生进程的 stderr 没人看得见。"""
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(os.path.join(CACHE_DIR, "picker.log"), "a") as f:
            import time
            f.write(f"{time.strftime('%F %T')} {msg}\n")
    except OSError:
        pass

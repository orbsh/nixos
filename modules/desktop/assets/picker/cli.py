#!/usr/bin/env python3
"""picker 驱动：把「领域 provider」与「launcher 适配器」拼起来。

子命令：
  providers                           列 provider、它的前缀与动作
  list <provider>                     dmenu 的 command：输出纯文本条目行
  open <provider> [verb]              快捷键：记会话（锚点 + verb）再打开面板
                                       inline 适配器（noctalia dmenu / rofi）在这里就地取选择
  act <provider> [selection]          dmenu 的 exec：从回传文本还原条目
  config [provider ...]               打印该适配器需要的配置片段（适配器用 --adapter 指定）

会话记录（~/.cache/picker/session.json）不是多余的：launcher 打开的那一刻「当前窗口」
就没有了——niri 实测，layer 面板持有键盘时没有任何窗口 is_focused。所以锚点必须在按键
那一刻记下来，激活时再取出来用。verb 也走同一份记录：单动作的 launcher 靠两个快捷键
各带一个 verb，多动作的 launcher 可以在这份记录里查 ALTERNATES，把同一选中项分给不同按键。
"""

import argparse
import os
import sys

import core

DEFAULT_ADAPTER = os.environ.get("PICKER_ADAPTER", "noctalia")


def cmd_providers(_args):
    for name in core.PROVIDER_NAMES:
        p = core.provider(name)
        verbs = ", ".join(sorted(getattr(p, "ACTIONS", {}))) or "(none)"
        print(f"{name:8s} /{p.PREFIX:4s} {p.LABEL:14s} verbs: {verbs}")
    return 0


def _by_selection(records, rows, selection):
    """把回传的显示行按行号对回记录。

    inline 激活（`noctalia dmenu`、rofi）把选择从同一进程的 stdout 交回来，没有 shell
    参与，所以不需要从文本里反解 payload——行号就是身份，标题里有什么字符都无所谓。
    """
    for idx, line in enumerate(rows.split("\n")):
        if line == selection:
            return records[idx] if idx < len(records) else None
    return None


def cmd_list(args):
    p = core.provider(args.provider)
    a = core.adapter(args.adapter)
    session = core.read_session()
    anchor = session.get("anchor") if session.get("provider") == args.provider else None
    if anchor is None:
        anchor = p.anchor()
    rows = a.render(p.records(anchor))
    if rows:
        print(rows)
    return 0


def _dispatch(p, rec, session, key=None):
    verb = (session.get("alternates") or {}).get(key) or session.get("verb") or "focus"
    fn = getattr(p, "ACTIONS", {}).get(verb)
    if fn is None:
        core.note(f"act: provider {p.__name__} has no verb {verb!r}")
        return 1
    fn(rec, session)
    core.clear_session()
    return 0


def cmd_open(args):
    p = core.provider(args.provider)
    a = core.adapter(args.adapter)
    anchor = p.anchor()
    session = {
        "provider": args.provider,
        "verb": args.verb,
        "adapter": args.adapter,
        "anchor": anchor,
        # 只有支持多动作的 launcher 才用得上：单动作的适配器忽略它，两个方向各开一次
        "alternates": (getattr(p, "ALTERNATES", {}).get(args.verb, {})
                       if getattr(a, "MULTI_ACTION", False) else {}),
    }
    if a.ACTIVATION == "inline":
        records = p.records(anchor)
        rows = a.render(records)
        selection, key = a.pick(p.PREFIX, rows)
        if not selection:
            return 0
        rec = _by_selection(records, rows, selection)
        if rec is None:
            core.note(f"open: selection not in list: {selection!r}")
            return 1
        return _dispatch(p, rec, session, key)
    core.write_session(session)
    a.open_picker(p.PREFIX)
    return 0


def cmd_act(args):
    p = core.provider(args.provider)
    session = core.read_session()
    if session.get("provider") != args.provider:
        session = {}
    if args.dry:
        session["dry"] = True
    rec = p.resolve(args.selection, session)
    if rec is None:
        core.note(f"act: cannot resolve {args.selection!r}")
        return 1
    return _dispatch(p, rec, session, args.key)


def cmd_config(args):
    a = core.adapter(args.adapter)
    names = args.providers or core.PROVIDER_NAMES
    stanza = getattr(a, "stanza", None)
    if stanza is None:
        raise SystemExit(f"picker: adapter {a.NAME!r} 没有配置片段要写（条目由 provider 出）")
    for name in names:
        p = core.provider(name)
        print(stanza(name, p.PREFIX, p.LABEL, p.GLYPH))
        print()
    return 0


def main(argv):
    ap = argparse.ArgumentParser(prog="picker", description=__doc__.splitlines()[0])
    ap.add_argument("--adapter", default=DEFAULT_ADAPTER)
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("providers", help="列 provider 与它们的动作")


    p_list = sub.add_parser("list", help="输出条目行（launcher 的 command）")
    p_list.add_argument("provider")

    p_open = sub.add_parser("open", help="记会话并打开面板（快捷键）")
    p_open.add_argument("provider")
    p_open.add_argument("verb", nargs="?", default="focus")

    p_act = sub.add_parser("act", help="还原条目并执行（launcher 的 exec）")
    p_act.add_argument("provider")
    p_act.add_argument("selection", nargs="?", default="")
    p_act.add_argument("--key", default=None, help="多动作 launcher 回传的按键名")
    p_act.add_argument("--dry", action="store_true", help="只打印将执行的 niri 动作")

    p_cfg = sub.add_parser("config", help="打印适配器需要的配置片段")
    p_cfg.add_argument("providers", nargs="*")

    args = ap.parse_args(argv)
    handler = {
        "providers": cmd_providers,
        "list": cmd_list,
        "open": cmd_open,
        "act": cmd_act,
        "config": cmd_config,
    }[args.cmd]
    return handler(args)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
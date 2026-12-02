#!/usr/bin/env python3
"""herdr 插件 local.clickable-notify：agent 干完 / 需要你操作时发一条可点击的通知。

为什么不用 herdr 自带的 toast：它的 Notify 调用 actions 数组为空，而 Noctalia
只在发送方提供 default 动作（且排第一）时才把点击转发回来，所以点 herdr 的通知
必然没反应。这里自己发，点击后抬 Ghostty 并切到那个 pane。

事件负载（herdr 注入到 HERDR_PLUGIN_EVENT_JSON）：
  {"event":"pane_agent_status_changed",
   "data":{"pane_id","workspace_id","agent_status","agent"}}
"""
import json
import os
import sys

HOME = os.path.expanduser("~")


def load_modules():
    """notify-jump 核心 + 本工具自己的 provider（providers/herdr.py）。"""
    sys.path.insert(0, os.path.join(HOME, ".config/notify-jump"))
    sys.path.insert(0, os.path.join(HOME, ".config/notify-jump/providers"))
    import herdr  # noqa: PLC0415 - providers/herdr.py
    import notify_send  # noqa: PLC0415
    return herdr, notify_send


def main():
    raw = os.environ.get("HERDR_PLUGIN_EVENT_JSON") or ""
    if not raw:
        return 0
    try:
        event = json.loads(raw)
    except json.JSONDecodeError:
        return 0

    data = event.get("data") or {}
    status = data.get("agent_status")
    # herdr 的完成态有两种：报告完成（集成/`pane report-agent`）是 done，屏幕检测
    # 退回的是 idle（hermes 这类没有信号的老 agent 走 fallback_idle）。两个都算
    # 「干完了」，否则只按 idle 过滤时，带集成的 agent 永远不会发通知。
    if status not in ("done", "idle", "blocked"):
        return 0
    # hermes 的完成通知归 Hermes 的 on_session_end hook（标题、耗时、本轮提问都在
    # 里面，且在 herdr 之外跑的会话也覆盖）。这里再发一条就是同一件事两条通知。
    if (data.get("agent") or "").strip() == "hermes":
        return 0
    pane = data.get("pane_id") or ""
    if not pane:
        return 0

    herdr, notify_send = load_modules()

    info = ((herdr.herdr_json("pane", "get", pane) or {}).get("result") or {}).get("pane") or {}
    # 前台窗口不打扰（与 herdr 自己 toast 的语义一致：只提醒后台工作区）
    if info.get("focused") is True:
        return 0

    ws = info.get("workspace_id") or ""
    cwd = info.get("foreground_cwd") or info.get("cwd") or ""
    agent = next((a.get("agent") for a in herdr.agents()
                  if a.get("pane_id") == pane and a.get("agent")), "")
    workspaces = ((herdr.herdr_json("workspace", "list") or {}).get("result") or {}).get("workspaces") or []
    ws_label = next((w.get("label") for w in workspaces
                     if w.get("workspace_id") == ws and w.get("label")), "")

    title = "Agent 等你操作" if status == "blocked" else "Agent 干完了"
    body = " · ".join([agent or "agent", ws_label or "workspace", cwd or "?"])

    # 60s：toast 的存活期就是 Mod+Tab 补点的有效期
    notify_send.send(["-a", "Herdr", "-t", "60000", title, body], "agent:" + pane)
    return 0


if __name__ == "__main__":
    sys.exit(main())
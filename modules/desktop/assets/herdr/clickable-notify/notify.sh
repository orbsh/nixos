#!/usr/bin/env bash
# 背景里的 agent 干完 / 需要你操作时，发一条「可点击」的通知，点击后抬 Ghostty 并
# 切到那个 pane。
#
# 为什么不用 herdr 自带的 toast：它的 Notify 调用 actions 数组为空，而 Noctalia 只在
# 发送方提供 default 动作（且排第一）时才把点击转发回来，所以点 herdr 的通知必然没反应。
# 这里用 notify-send -A 自己发：点击时 notify-send 把动作 key 打到 stdout。
set -u

# 事件钩子的环境里没有用户 profile / system path，显式补上（herdr、niri、python3 都在这）
export PATH="$HOME/.nix-profile/bin:/etc/profiles/per-user/$(id -un)/bin:/run/current-system/sw/bin:/usr/bin:/bin"

json="${HERDR_PLUGIN_EVENT_JSON:-}"
[[ -n $json ]] || exit 0

status=$(jq -r '.data.agent_status // empty' <<<"$json" 2>/dev/null)
case "$status" in
  idle | blocked) ;;
  *) exit 0 ;;
esac

pane=$(jq -r '.data.pane_id // empty' <<<"$json" 2>/dev/null)
[[ -n $pane ]] || exit 0

herdr="${HERDR_BIN_PATH:-herdr}"
export HERDR_SOCKET_PATH="${HERDR_SOCKET_PATH:-$HOME/.config/herdr/herdr.sock}"

pane_json=$("$herdr" pane get "$pane" 2>/dev/null) || exit 0
# 前台窗口不打扰（与 herdr 自己 toast 的语义一致：只提醒后台工作区）
[[ $(jq -r '.result.pane.focused // false' <<<"$pane_json") == true ]] && exit 0

ws=$(jq -r '.result.pane.workspace_id // empty' <<<"$pane_json")
cwd=$(jq -r '.result.pane.foreground_cwd // .result.pane.cwd // empty' <<<"$pane_json")

agent=$("$herdr" agent list 2>/dev/null | jq -r --arg p "$pane" \
  '.result.agents[] | select(.pane_id == $p) | .agent' | head -1)
ws_label=$("$herdr" workspace list 2>/dev/null | jq -r --arg w "$ws" \
  '.result.workspaces[] | select(.workspace_id == $w) | .label' | head -1)

if [[ $status == blocked ]]; then
  title="Agent 等你操作"
else
  title="Agent 干完了"
fi
body="${agent:-agent} · ${ws_label:-workspace} · ${cwd:-?}"

# notify-send -A 会阻塞到点击（20s 上限）；必须脱离事件钩子进程，否则钩子被拖住。
setsid bash -c '
  action=$(notify-send -a Herdr -A "default=跳转" -t 20000 "$1" "$2")
  [[ $action == default ]] && exec python3 "$HOME/.config/noctalia/herdr.py" goto "$3"
' notify-jump "$title" "$body" "agent:$pane" >/dev/null 2>&1 &
exit 0
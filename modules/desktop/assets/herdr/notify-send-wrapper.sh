#!/usr/bin/env bash
# notify-send 包装：让 pane 里任何程序发的普通通知也「可点击、点了跳回该 pane」。
#
# 前提（实测）：Noctalia 只在发送方提供 default 动作、且排第一时才把点击转发回来。
# 一般程序调 notify-send 不带动作，点击就是死的。包装层补上这个动作。
#
# 契约保持：
#   调用方自己带了 -A/--action（说明它要自己处理点击、并且依赖 stdout 里的动作键）
#   → 原样交给真实二进制，绝不改它的行为（Hermes 的 notify-done.sh 就属于这类）。
#   不在 herdr pane 里（没有 HERDR_PANE_ID）→ 原样交给真实二进制。
set -u

real="${NOTIFY_REAL:-notify-send}"

# 1) 调用方自己管理动作/等待语义 → 完全透传
for a in "$@"; do
  case "$a" in
    -A | --action | --action=*) exec "$real" "$@" ;;
  esac
done

# 2) 没有 pane 上下文 → 透传（发得出去，只是点击不承诺跳转）
pane="${HERDR_PANE_ID:-}"
[[ -n $pane ]] || exec "$real" "$@"

export PATH="$HOME/.nix-profile/bin:/etc/profiles/per-user/$(id -un)/bin:/run/current-system/sw/bin:/usr/bin:/bin"
export HERDR_SOCKET_PATH="${HERDR_SOCKET_PATH:-$HOME/.config/herdr/herdr.sock}"
herdr="${HERDR_BIN_PATH:-herdr}"

# 3) 目标：有 agent 的 pane 用 agent:<pane>（可精确聚焦）；纯 shell pane 退到 workspace
target=$(
  "$herdr" agent list 2>/dev/null |
    jq -r --arg p "$pane" '.result.agents[] | select(.pane_id == $p) | "agent:" + $p' 2>/dev/null |
    head -1
)
if [[ -z $target ]]; then
  ws=$("$herdr" pane get "$pane" 2>/dev/null | jq -r '.result.pane.workspace_id // empty' 2>/dev/null)
  [[ -n $ws ]] && target="workspace:$ws"
fi
[[ -n ${target:-} ]] || exec "$real" "$@"

# 4) 后台发送：加 default 动作，点击后跳转；调用方不必等待（它本来也没等）
export JUMP_TARGET="$target"
setsid bash -c '
  action=$("$1" -A "default=跳转" "${@:2}")
  [[ $action == default ]] && exec python3 "$HOME/.config/noctalia/herdr.py" goto "$JUMP_TARGET"
' notify-jump "$real" "$@" >/dev/null 2>&1 &
exit 0
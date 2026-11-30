#!/usr/bin/env bash
# herdr CLI 包装：唯一目的是把 `herdr notification show` 变成「可点击、点了跳回发起处」。
#
# 背景（实测）：herdr 0.9.5 发到 org.freedesktop.Notifications 的 Notify 调用里
# actions 数组是空的，而 Noctalia 只在发送方提供 default 动作（且排第一）时才把点击
# 转发回来 —— 所以 herdr 自己发的通知点了没反应。herdr 的 notification show 也没有
# 任何 --action 之类选项（只有 --body/--position/--sound），只能在发送端拦截。
#
# 规则：任何在 pane 里执行 `herdr notification show ...` 的调用，都会变成
#   notify-send -A "default=跳转"，点击时抬 Ghostty 并切回发起通知的那个 pane。
# 其余子命令原样转发给真实二进制（HERDR_REAL）。
set -u

real="${HERDR_REAL:-herdr}"

if [[ ${1:-} == notification && ${2:-} == show ]]; then
  shift 2
  title="" body="" sound="" pane_arg=""
  while (($#)); do
    case "$1" in
      --body) body="${2:-}"; shift 2 || shift ;;
      --body=*) body="${1#*=}"; shift ;;
      --sound) sound="${2:-}"; shift 2 || shift ;;
      --sound=*) sound="${1#*=}"; shift ;;
      --position) shift 2 || shift ;;
      --position=*) shift ;;
      -h | --help) exec "$real" notification show --help ;;
      -*)
        shift
        ;;
      *)
        title="$1"
        shift
        ;;
    esac
  done

  # 标题为空或显式要帮助时交回真实二进制，保持它的报错/帮助行为
  if [[ -z $title ]]; then
    exec "$real" notification show "$@"
  fi

  export PATH="$HOME/.nix-profile/bin:/etc/profiles/per-user/$(id -un)/bin:/run/current-system/sw/bin:/usr/bin:/bin"
  export HERDR_SOCKET_PATH="${HERDR_SOCKET_PATH:-$HOME/.config/herdr/herdr.sock}"

  # 发起通知的 pane：pane 内调用时 herdr 会注入 HERDR_PANE_ID；否则退回当前焦点 pane
  pane="${HERDR_PANE_ID:-${pane_arg:-}}"
  if [[ -z $pane ]]; then
    pane=$("$real" pane current 2>/dev/null | jq -r '.result.pane.pane_id // empty' 2>/dev/null)
  fi

  # 立刻按 herdr 的 CLI 契约回复，调用方不必等到有人点击
  printf '{"id":"cli:notification:show","result":{"reason":"shown","shown":true,"type":"notification_show"}}\n'

  if [[ -n $pane ]]; then
    # 有 agent 的 pane 用 agent 目标（能精确聚焦）；纯 shell pane 只能退到 workspace
    target=$(
      "$real" agent list 2>/dev/null |
        jq -r --arg p "$pane" '.result.agents[] | select(.pane_id == $p) | "agent:" + $p' 2>/dev/null |
        head -1
    )
    if [[ -z $target ]]; then
      ws=$("$real" pane get "$pane" 2>/dev/null | jq -r '.result.pane.workspace_id // empty' 2>/dev/null)
      [[ -n $ws ]] && target="workspace:$ws"
    fi
    if [[ -n ${target:-} ]]; then
      setsid bash -c '
        action=$(notify-send -a Herdr -A "default=跳转" -t 20000 "$1" "$2")
        [[ $action == default ]] && exec python3 "$HOME/.config/noctalia/herdr.py" goto "$3"
      ' notify-jump "$title" "${body:-$pane}" "$target" >/dev/null 2>&1 &
      exit 0
    fi
  fi

  # 拿不到 pane 上下文：发一条普通通知，不承诺点击
  setsid notify-send -a Herdr "$title" "${body:-}" >/dev/null 2>&1 &
  exit 0
fi

exec "$real" "$@"
# herdr 终端复用（独立单元，引入即开启）
{ pkgs, lib, theme, ... }:
let
  # herdr 的主题段由 assets/themes.nix 生成：基底主题名 + 可选 token 覆盖。
  # 单独拼好再插进 heredoc，避免在缩进字符串里嵌多段 '' 逻辑。
  themeSection = lib.concatStrings (
    [ "[theme]\n" "name = \"${theme.herdr.base}\"\n" ]
    ++ lib.optional (theme.herdr.custom != { }) (
      "\n[theme.custom.light]\n"
      + lib.concatStrings (lib.mapAttrsToList (k: v: "${k} = \"${v}\"\n") theme.herdr.custom)
    )
  );

  # PATH 上的 `herdr` 是包装脚本：拦截 `notification show`，改成带 default 动作的
  # notify-send（点击跳回发起通知的 pane），其余子命令原样转发给真实二进制。
  # 原因：herdr 0.9.5 自己发的 Notify actions 数组为空，点了没有任何效果。
  # 实现是 Python（assets/herdr/herdr-wrapper.py），内部跳转走
  # ~/.config/notify-jump/providers/herdr.py（与通知核心解耦，见 units/notifications.nix）。
  herdrCli = pkgs.writeShellScriptBin "herdr" ''
    export HERDR_REAL=${pkgs.herdr}/bin/herdr
    exec ${pkgs.python3}/bin/python3 ${../assets/herdr/herdr-wrapper.py} "$@"
  '';
in {
  # PATH 上的 notify-send 包装在 units/notifications.nix（niri 级，与 herdr 无关）。
  home.packages = [
    herdrCli # 包装版：PATH 上的 herdr（notification show 可点击跳转）
  ];

  # ── herdr 配置 ────────────────────────────────────────────────
  xdg.configFile."herdr/config.toml".text = ''
    # 关闭首次启动的 onboarding 设置弹窗（config 是只读 symlink，界面里保存不了）
    onboarding = false

    # 主题跟随 desktop.theme（数据在 assets/themes.nix）：
    # 基底主题名 + token 覆盖；gruvbox-light 时覆盖为空（用原生内置）。
    # pane 的终端底色由 Ghostty 的主题决定，这里只管 herdr 自己画的侧栏/选中/强调色。
    ${themeSection}

    [keys]
    # 前缀键：Alt+s（保留作备份，高频动作走免 prefix 直接 chord）
    prefix = "alt+s"

    # Zellij 风格：高频动作免 prefix，ctrl+alt+单键直接触发
    goto = ["prefix+o", "ctrl+alt+o"]              # workspace picker（Noctalia 启动器 /h 也有一份）
    focus_pane_left = ["prefix+h", "ctrl+alt+h"]
    focus_pane_down = ["prefix+j", "ctrl+alt+j"]
    focus_pane_up = ["prefix+k", "ctrl+alt+k"]
    focus_pane_right = ["prefix+l", "ctrl+alt+l"]
    split_vertical = ["prefix+0", "ctrl+alt+0"]
    split_horizontal = ["prefix+minus", "ctrl+alt+minus"]
    new_tab = ["prefix+t", "ctrl+alt+t"]
    next_tab = ["prefix+n", "ctrl+alt+n"]
    previous_tab = ["prefix+p", "ctrl+alt+p"]
    close_pane = ["prefix+c", "ctrl+alt+c"]
    zoom = ["prefix+z", "ctrl+alt+z"]
    edit_scrollback = ["prefix+e", "ctrl+alt+e"]
    copy_mode = ["prefix+[", "ctrl+alt+["]

    [terminal]
    # 新窗口/面板默认打开 nushell
    default_shell = "nu"

    # 新面板继承当前激活面板的 cwd（agent 在项目里改文件，开 panel 即在项目里 git diff）
    new_cwd = "follow"

    [ui]
    # tmux 风格：无独立边框和外框；pane 间用空行缝隙分隔（共享边框线太占行）
    pane_borders = true
    pane_outer_borders = false
    pane_gaps = false

    # 鼠标：拖拽调分屏边界 + 滚轮滚动；pane 内应用请求鼠标时仍归应用
    mouse_capture = true

    # agent 状态用静态图标（非色点）：blocked/working/done/idle 各异
    status_indicators = "symbols"

    # workspace 只有一个标签页时隐藏顶栏
    hide_tab_bar_when_single_tab = true

    # agent 完成/需要你时的桌面通知：由本地插件 local.clickable-notify 自己发
    # （notify-send -A default=跳转，点击后抬 Ghostty 并 focus 对应 pane）。
    # herdr 自带的 system toast 必须关掉，否则一条事两条通知，而且它发的 Notify
    # actions 数组为空 —— 点它没有任何效果（Noctalia 只转发 sender 提供的 default 动作）。
    [ui.toast]
    delivery = "off"

    # 状态提示音（内置音：完成 / 需要审批各一）
    [ui.sound]
    enabled = true
  '';

  # ── hermes agent 状态检测覆盖 ─────────────────────────────────
  # 上游 manifest（hermes 2026.07.24.1）只认 OSC 标题 ⏳/✓/⚠ 和 "ctrl+c to interrupt"；
  # 当前 Hermes 0.23 两样都不发（无窗口标题，忙时输入框提示是 locales/en.yaml 的
  # composer.placeholder_busy_*），于是状态永远落到 idle fallback。这里补 working 规则。
  # 本地覆盖优先于 remote；改完 `herdr server reload-agent-manifests` 热生效。
  xdg.configFile."herdr/agent-detection/hermes.toml".text = ''
    id = "hermes"
    version = "2026.11.20.1"
    min_engine_version = 2
    updated_at = "2026-11-20T08:30:00Z"
    aliases = ["hermes-agent"]

    [[rules]]
    id = "osc_title_blocked"
    state = "blocked"
    priority = 1100
    region = "osc_title"
    visible_blocker = true
    regex = ['^⚠[\u{fe0e}\u{fe0f}]?(?:\s|$)']

    [[rules]]
    id = "osc_title_working"
    state = "working"
    priority = 1050
    region = "osc_title"
    visible_working = true
    regex = ['^⏳[\u{fe0e}\u{fe0f}]?(?:\s|$)']

    # Hermes 0.23 busy composer placeholders (locales/en.yaml composer.placeholder_busy_*).
    # The TUI emits no OSC window title and no "ctrl+c to interrupt" hint, so these
    # three lines are the only live working signal on screen.
    [[rules]]
    id = "busy_steer_hint"
    state = "working"
    priority = 1060
    region = "bottom_non_empty_lines(14)"
    visible_working = true
    contains = ["type to steer this turn"]

    [[rules]]
    id = "busy_redirect_hint"
    state = "working"
    priority = 1060
    region = "bottom_non_empty_lines(14)"
    visible_working = true
    contains = ["type to redirect this turn"]

    [[rules]]
    id = "busy_queue_hint"
    state = "working"
    priority = 1060
    region = "bottom_non_empty_lines(14)"
    visible_working = true
    contains = ["type to queue a message for after this turn"]

    [[rules]]
    id = "dangerous_command_approval"
    state = "blocked"
    priority = 900
    region = "bottom_non_empty_lines(14)"
    visible_blocker = true
    any = [
      { contains = ["dangerous"] },
      { contains = ["approval"] },
      { contains = ["allow once", "deny"] },
      { line_regex = ['(?i)^\s*[▸>]?\s*1\.\s*allow'] },
    ]
    all = [
      { any = [{ contains = ["enter confirm"] }, { contains = ["enter to confirm"] }, { contains = ["↑/↓ to select"] }, { contains = ["show full command"] }] },
    ]

    [[rules]]
    id = "clarification_prompt"
    state = "blocked"
    priority = 900
    region = "bottom_non_empty_lines(14)"
    visible_blocker = true
    any = [
      { contains = ["hermes needs your"] },
      { line_regex = ['^\s*ask\s+\S'] },
      { contains = ["type your answer"] },
    ]
    all = [
      { any = [{ contains = ["enter confirm"] }, { contains = ["enter to confirm"] }, { contains = ["enter send"] }, { contains = ["press enter"] }, { contains = ["↑/↓ select"] }, { contains = ["↑/↓ to select"] }, { contains = ["other (type"] }] },
    ]

    [[rules]]
    id = "credential_prompt"
    state = "blocked"
    priority = 900
    region = "bottom_non_empty_lines(14)"
    visible_blocker = true
    any = [
      { contains = ["sudo password"] },
      { contains = ["skill setup"] },
      { contains = ["🔑", "for "] },
    ]

    [[rules]]
    id = "confirmation_prompt"
    state = "blocked"
    priority = 900
    region = "bottom_non_empty_lines(14)"
    visible_blocker = true
    all = [
      { any = [{ contains = ["approve once", "cancel"] }, { contains = ["start a new session", "keep going"] }] },
      { any = [{ contains = ["enter to confirm"] }, { contains = ["enter confirm"] }, { contains = ["type 1/2/3"] }, { contains = ["y/n quick"] }] },
    ]

    [[rules]]
    id = "interrupt_status_working"
    state = "working"
    priority = 950
    region = "bottom_non_empty_lines(5)"
    visible_working = true
    any = [
      { contains = ["msg=interrupt"] },
      { contains = ["ctrl+c to interrupt"] },
    ]

    [[rules]]
    id = "classic_cancel_working"
    state = "working"
    priority = 500
    region = "bottom_non_empty_lines(5)"
    visible_working = true
    contains = ["ctrl+c cancel"]

    [[rules]]
    id = "osc_title_idle"
    state = "idle"
    priority = 100
    region = "osc_title"
    visible_idle = true
    regex = ['^✓[\u{fe0e}\u{fe0f}]?(?:\s|$)']
  '';

  # ── 可点击通知插件（local.clickable-notify）────────────────────
  # 源码随仓库走，activation 里做 herdr plugin link —— 换机不用手动挂。
  # manifest 直接 exec /run/current-system/sw/bin/python3 notify.py（cwd = 插件根目录）。
  # 通知的通用部分（notify-send 包装、总线监听、窗口跳转）在 units/notifications.nix；
  # 这里只放 herdr 自己的那一块：pane/workspace 的内部跳转（providers/herdr.py），
  # 核心按文件名顺序问 provider，命中就用。
  xdg.configFile = {
    "notify-jump/providers/herdr.py".source = ../assets/herdr/providers/herdr.py;
    "herdr/plugins/local/clickable-notify/herdr-plugin.toml".source =
      ../assets/herdr/clickable-notify/herdr-plugin.toml;
    "herdr/plugins/local/clickable-notify/notify.py".source =
      ../assets/herdr/clickable-notify/notify.py;
  };

  home.activation.herdrLinkClickableNotify =
    lib.hm.dag.entryAfter [ "writeBoundary" ] ''
      ${pkgs.herdr}/bin/herdr plugin list 2>/dev/null | grep -q 'local\.clickable-notify' \
        || ${pkgs.herdr}/bin/herdr plugin link "$HOME/.config/herdr/plugins/local/clickable-notify" >/dev/null 2>&1 || true
    '';

  # herdr 不监视自己那份 config.toml：server 一直跑，改配置后不 reload 就还是旧值。
  # 症状是「配置明明写了 delivery="off"，桌面通知却照旧弹出」。socket 不存在时
  # 跳过，免得在 activation 里把 server 拉起来。
  home.activation.herdrReloadConfig =
    lib.hm.dag.entryAfter [ "herdrLinkClickableNotify" ] ''
      if [ -S "$HOME/.config/herdr/herdr.sock" ]; then
        ${pkgs.herdr}/bin/herdr server reload-config >/dev/null 2>&1 || true
      fi
    '';

  # ── Ghostty 默认启动 herdr ────────────────────────────────────
  programs.ghostty.settings.command = "${pkgs.herdr}/bin/herdr";
}

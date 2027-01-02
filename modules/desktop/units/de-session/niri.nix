# Niri 桌面子系统单元
# 归属：greetd + tuigreet 登录后启动 niri 会话；组件经 de-session 的 desktop-niri.target 拉起。
# 纳入由 imports 决定（引本单元 = 装 niri），运行时有 dispatcher 按活跃 DE 拉起其 target。
{ config, pkgs, lib, user, theme, ... }:

let
  # 桌面 shell（Noctalia）启动脚本：补 WAYLAND_DISPLAY，回退扫 socket（同 quickshell 模式）
  noctaliaStartup = pkgs.writeShellScript "noctalia-startup" ''
    export PATH=${pkgs.coreutils}/bin:${pkgs.findutils}/bin:/run/wrappers/bin:$PATH
    if [ -z "$WAYLAND_DISPLAY" ]; then
      # 排除 niri 给沙箱客户端开的 wayland-N-restricted（缺 layer-shell/session-lock）
      wl=$(find /run/user/$UID -maxdepth 1 -name 'wayland-*' ! -name 'wayland-*-restricted' -type s 2>/dev/null | head -n 1)
      [ -n "$wl" ] && export WAYLAND_DISPLAY="$(basename "$wl")"
    fi
    exec ${pkgs.noctalia}/bin/noctalia
  '';

  # 熄屏 +（不插电则）suspend：依据 /sys/class/power_supply/BAT1/status。
  # 熄屏用 niri 原生命令（niri msg action power-off-monitors，走 DPMS）——
  # wlopm 依赖 wlr-output-power-management-v1 协议，niri 不实现，改用它无效。
  # 由 swayidle timeout 630 触发；脚本需 WAYLAND_DISPLAY/NIRI_SOCKET（继承自 swayidle）。
  idleOff = pkgs.writeShellScript "niri-idle-off" ''
    if [ "$(cat /sys/class/power_supply/BAT1/status 2>/dev/null)" = "Discharging" ]; then
      /run/current-system/sw/bin/systemctl suspend
    else
      # 插电：仅熄屏
      ${pkgs.procps}/bin/pgrep -x niri >/dev/null && ${pkgs.niri}/bin/niri msg action power-off-monitors
    fi
  '';

  # 屏幕两点测距（Win+Ctrl+S）：从 A 拖到 B，算直线距离 + 宽×高。
  # 显示走 notify-send（若有通知守护）；同时 wl-copy 复制到剪贴板保证可取。
  measure = pkgs.writeShellScriptBin "niri-measure" ''
    set -eu
    geom=$(${pkgs.slurp}/bin/slurp -f '%w %h' 2>/dev/null || true)
    [ -z "$geom" ] && exit 0
    read -r w h <<< "$geom"
    d=$(${pkgs.python3}/bin/python3 -c "import math;print(round(math.hypot($w,$h)))")
    printf -v msg '距离 %spx（宽×高 %sx%s）' "$d" "$w" "$h"
    ${pkgs.libnotify}/bin/notify-send -t 3000 '屏幕测量' "$msg" 2>/dev/null || true
    printf '%s\n' "$msg" | ${pkgs.wl-clipboard}/bin/wl-copy
  '';

  # 录屏开关（Mod+Shift+R）：按一次开录，再按一次停止并收尾。
  # wl-screenrec 走 GPU 零拷贝硬编（本机 AMD → VAAPI）；SIGINT 是它的正常停止信号，
  # 收到后写完 mp4 的 moov 再退，所以要等它退出后才报「已保存」。
  # 要录系统声音就在命令行加 `--audio --audio-device <sink 的 monitor 源>`
  # （默认的 --audio 抓的是默认采集设备，也就是麦克风）。
  recordToggle = pkgs.writeShellScriptBin "niri-record" ''
    set -u
    state="''${XDG_RUNTIME_DIR:-/tmp}/niri-record.state"
    outdir="$HOME/Videos/Screencasts"
    notify() { ${pkgs.libnotify}/bin/notify-send -t 3000 "$@" 2>/dev/null || true; }

    if [ -f "$state" ]; then
      { read -r pid; read -r file; } < "$state"
      rm -f "$state"
      if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
        kill -INT "$pid" 2>/dev/null || true
        i=0
        while kill -0 "$pid" 2>/dev/null && [ "$i" -lt 50 ]; do
          ${pkgs.coreutils}/bin/sleep 0.1; i=$((i+1))
        done
        if kill -0 "$pid" 2>/dev/null; then
          kill -TERM "$pid" 2>/dev/null || true
          notify "录屏" "收尾超时，已强制停止：$file"
        else
          notify "录屏已保存" "$file"
        fi
      fi
      exit 0
    fi

    ${pkgs.coreutils}/bin/mkdir -p "$outdir"
    file="$outdir/Screencast_$(${pkgs.coreutils}/bin/date +%Y%m%d_%H%M%S).mp4"
    log="''${XDG_RUNTIME_DIR:-/tmp}/niri-record.log"
    # AMD 没有 low-power VAAPI 入口点：不加这句会先失败一次再回退（日志里一条警告），
    # --low-power=off 直接走正常编码路径。
    ${pkgs.wl-screenrec}/bin/wl-screenrec --low-power=off -f "$file" </dev/null >"$log" 2>&1 &
    pid=$!
    ${pkgs.coreutils}/bin/sleep 0.5
    if ! kill -0 "$pid" 2>/dev/null; then
      notify "录屏启动失败" "wl-screenrec 立即退出，见 $log"
      exit 1
    fi
    printf '%s\n%s\n' "$pid" "$file" > "$state"
    notify "正在录屏" "再按 Mod+Shift+R 停止 → $(${pkgs.coreutils}/bin/basename "$file")"
  '';

  # 闲置守护：超时锁屏（Noctalia 锁屏 UI）→ 再熄屏 → 不插电时额外 suspend。
  swayidleStartup = pkgs.writeShellScript "swayidle-startup" ''
    export PATH=${pkgs.coreutils}/bin:${pkgs.findutils}/bin:/run/wrappers/bin:$PATH
    if [ -z "$WAYLAND_DISPLAY" ]; then
      # 排除 niri 给沙箱客户端开的 wayland-N-restricted（缺 layer-shell/session-lock）
      wl=$(find /run/user/$UID -maxdepth 1 -name 'wayland-*' ! -name 'wayland-*-restricted' -type s 2>/dev/null | head -n 1)
      [ -n "$wl" ] && export WAYLAND_DISPLAY="$(basename "$wl")"
    fi
    # swayidle 由 niri 会话拉起时已带 NIRI_SOCKET；这里按 same 惯例回退推导
    if [ -z "$NIRI_SOCKET" ] && [ -n "$WAYLAND_DISPLAY" ]; then
      export NIRI_SOCKET="$(find /run/user/$UID -maxdepth 1 -name "niri.$WAYLAND_DISPLAY.*.sock" 2>/dev/null | head -n 1)"
    fi
    exec ${pkgs.swayidle}/bin/swayidle \
      timeout 600 '${pkgs.noctalia}/bin/noctalia msg session lock' \
      timeout 630 '${idleOff}' \
      after-resume '${pkgs.niri}/bin/niri msg action power-on-monitors' \
      before-sleep '${pkgs.noctalia}/bin/noctalia msg session lock'
  '';
in
{
  programs.niri.enable = true;

  # 注册活跃检测谓词 → 供 de-session dispatcher 拉起 desktop-niri.target
  desktop.sessions.niri.predicate = "${pkgs.procps}/bin/pgrep -x niri";

  # niri 读取 ~/.config/niri/config.kdl（NixOS 层 programs.niri 只负责安装+注册会话，不管理配置）
  # 写成函数是为了拿到 Home Manager 的 lib（`lib.hm.dag` 只在 HM 侧存在）。
  home-manager.users.${user} = { lib, ... }: {
    # slurp：屏幕两点测距；satty：gloss 的图片批注编辑器（gloss 的入口自己也带一份）。
    # 截图本身走 niri 内置（screenshot / screenshot-screen / screenshot-window），不再需要 grim。
    home.packages = [ pkgs.noctalia pkgs.swayidle pkgs.hyprpicker pkgs.xwayland-satellite
                      measure recordToggle pkgs.slurp pkgs.satty pkgs.wl-screenrec ];

    xdg.configFile."niri/config.kdl" = {
      source = ../../assets/niri/config.kdl;
      force = true;   # 覆盖可能遗留的本地 config
    };

    # 焦点环颜色（config.kdl 里 include 进来）：由 desktop.theme 决定，见 assets/themes.nix
    xdg.configFile."niri/theme.kdl" = {
      force = true;
      text = ''
        layout {
            focus-ring {
                active-color "${theme.niri.focus}"
                inactive-color "${theme.niri.inactive}"
                urgent-color "${theme.niri.urgent}"
            }
            border {
                active-color "${theme.niri.focus}"
                urgent-color "${theme.niri.urgent}"
            }
        }
      '';
    };

    # Noctalia v5 配置（`assets/noctalia/config.toml` 独立文件）
    xdg.configFile."noctalia/config.toml" = {
      source = ../../assets/noctalia/config.toml;
      force = true;   # 覆盖 GUI 可能写出的占位
    };

    # cwdhist provider 脚本（启动器 /cwd 前缀查询用；以 python3 调用，无需 +x）
    xdg.configFile."noctalia/cwdhist.py" = {
      source = ../../assets/noctalia/cwdhist.py;
    };

    # 启动器流程的统一包（picker）：领域 provider（lk_*.py）＋ launcher 适配器（ad_*.py）
    # ＋ 驱动器 cli.py。换 launcher 只写一个新的 ad_*.py，provider 与 cli 不动。
    #
    # 整目录由一个 derivation 出，run 入口在目录里生成 —— 目录源与同目录下的单文件条目
    # 会打架，所以不拆成两条。入口必须兜住两件事：
    #   1) launcher 的 command/exec 走 `/bin/sh -lc`，登录 shell 的 PATH 里没有
    #      home-manager 的 profile（$USER 在那种环境里可能是空的，路径变成
    #      /etc/profiles/per-user//bin），裸 `python3` 会静默失败 —— 解释器用构建期绝对路径；
    #   2) 不假设 XDG_CONFIG_HOME，按入口自身位置找 cli.py。
    xdg.configFile."picker" = {
      recursive = true;
      source = pkgs.runCommand "picker" { } ''
        mkdir -p $out
        cp ${../../assets/picker}/*.py $out/
        cat > $out/run <<'RUN'
        #!/bin/sh
        # 用法：run <providers|list|open|act|config> ...
        exec ${pkgs.python3}/bin/python3 "$(dirname "$0")/cli.py" "$@"
        RUN
        chmod +x $out/run
      '';
    };

    # 本地 Luau 插件（/q 最近目录：目录 → 打开方式两级菜单）
    # 插件必须落在 $XDG_DATA_HOME/noctalia/plugins/<author>/<plugin>/，再在 config.toml 的
    # [plugins] enabled 里列插件 id 才会加载。catalog.toml 是插件目录索引（path 源也读它）。
    xdg.dataFile."noctalia/plugins/catalog.toml" = {
      source = ../../assets/noctalia/plugins/catalog.toml;
    };
    xdg.dataFile."noctalia/plugins/local/cwd/plugin.toml" = {
      source = ../../assets/noctalia/plugins/local/cwd/plugin.toml;
    };
    xdg.dataFile."noctalia/plugins/local/cwd/cwd.luau" = {
      source = ../../assets/noctalia/plugins/local/cwd/cwd.luau;
    };

    systemd.user.services.noctalia = {
      Unit = {
        Description = "Noctalia desktop shell (niri session)";
        PartOf = [ "graphical-session.target" ];
        After = [ "graphical-session.target" ];
      };
      Service = {
        Type = "simple";
        ExecStart = noctaliaStartup;
        Restart = "on-failure";
        RestartSec = "3s";
        # 启动器拉起的东西继承 shell 的 cgroup（`systemctl --user status noctalia.service`
        # 里能看到 ghostty、vivaldi 的 renderer 等，几十个进程），而默认 KillMode=control-group
        # 会在每次 restart 时对整个 cgroup 发 SIGTERM —— 也就是一次 switch 关掉所有窗口。
        # 只杀主进程：重启 shell 不该带走它启动的应用；真正退出会话时 niri 一走，
        # Wayland 客户端本来就会全部断开。
        KillMode = "process";
      };
      # 不设 WantedBy=graphical-session.target —— 仅由 de-session 的 desktop-niri.target 随 niri 会话拉起
    };

    systemd.user.services.swayidle = {
      Unit = {
        Description = "Idle daemon: auto-lock + DPMS off + suspend on battery (niri session)";
        PartOf = [ "graphical-session.target" ];
        After = [ "graphical-session.target" "noctalia.service" ];
      };
      Service = {
        Type = "simple";
        ExecStart = swayidleStartup;
        Restart = "on-failure";
        RestartSec = "3s";
      };
    };

    # Noctalia 5.7.0 的 config-reload 会丢掉 dmenu entry 的「行表」：启动器里条目照常
    # 列出（command 是好的），但回车不派发 exec（picker 连 act 都收不到，日志空白），
    # 只有重启进程才恢复。switch 换掉 ~/.config/noctalia/config.toml 的符号链接正好
    # 会触发它的文件监视，于是每次 switch 都静默埋一次雷。这里在文件落盘后按需重启。
    #
    # 挂在 reloadSystemd 之后：单元定义要先被 systemd 读到，上面那条 KillMode=process 才
    # 在这次 switch 里生效。写在 writeBoundary 时，systemd 手里还是旧定义（control-group），
    # 这一次 restart 照样把 cgroup 端掉。
    home.activation.noctaliaRestartAfterSwitch =
      lib.hm.dag.entryAfter [ "reloadSystemd" ] ''
        if ${pkgs.systemd}/bin/systemctl --user is-active --quiet noctalia.service; then
          ${pkgs.systemd}/bin/systemctl --user restart noctalia.service || true
        fi
      '';
  };
}
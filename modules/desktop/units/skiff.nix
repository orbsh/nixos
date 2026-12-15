# skiff: 自持渲染器的浏览器（CEF）
# https://github.com/orbsh/skiff
#
# 部署形态：优先用仓库的 nix 预编译包（`nix build .#skiff` 产出的 `result/bin/skiffd`，
# 已是 release 二进制 + CEF 分发包 + 运行库 wrapper），没有 result 时回退到仓内
# `target/release/skiffd`（release 构建；不再使用 debug 产物）。配置留在 ~/.config/skiff
#（用户的 config.kdl / local.kdl，不链仓库）。
#
# skiff 直接链接 libcef.so。包内 wrapper 自己设置 CEF_PATH 与 LD_LIBRARY_PATH；本地
# release 回退仍依赖 skiff 仓 devShell 的运行库环境（`~/.cache/skiff/env`）。
{
  config,
  pkgs,
  lib,
  user,
  ...
}: let
  developMode = config.programs.developMode;
  localPath = "/home/${user}/world/skiff";

  buildHint =
    if developMode
    then "nix build .#skiff (or cargo build -p skiffd --features window --release) in ${localPath}"
    else "skiff binaries are not packaged in the store snapshot (desktop workstations run developMode)";

  # 产物在仓库自己的 target/ 与 result/ 下，**不走** ~/.config/skiff：那是 skiff 的配置目录
  # （config.kdl/local.kdl 住在里面），把它链去仓库会把用户配置盖掉。
  # 只认 release：nix 预编译包（result）优先，其次本地 release；debug 永远不会被启动。
  resolveBin = ''
    BIN=""
    for cand in "${localPath}/result/bin/skiffd" "${localPath}/target/release/skiffd"; do
      if [ -x "$cand" ]; then BIN="$cand"; break; fi
    done
    [ -n "$BIN" ] || { echo "skiffd: no release binary — ${buildHint}" >&2; exit 1; }
  '';

  # 运行环境只算一次，落成 ~/.cache/skiff/env，启动器 source 它。
  #
  # 为什么不是每次 `nix develop`：那是每次启动一次 flake 求值 + 一次源码拷贝，两个 nix 进程
  # 同时要 path: 输入时会排队（实测：窗口里跑着 devshell 时，后台保存会一直等锁），而 URL
  # 处理器每次点链接都要一条。环境定义仍然只有一处——skiff 仓自己的 devShell——这里是把它的
  # 结果抄进缓存文件，不是在模块里另抄一份库清单。缓存缺失/过期就当场重算一次。
  envTick = pkgs.writeShellScript "skiff-env-tick" ''
    out="''${XDG_CACHE_HOME:-$HOME/.cache}/skiff/env"
    mkdir -p "$(dirname "$out")"
    tmp="$out.new"
    # devShell 的 shellHook 会往 stdout 打一行横幅，所以只留 export 行——缓存文件是要 source 的。
    # git+file 而不是 path：path 会把整个目录（含 target/，几 GB）拷进 store，实测首次 316s。
    # git+file 只取被跟踪的文件。
    if ${pkgs.nix}/bin/nix develop "git+file://${localPath}" --command bash -c \
        'printf "export CEF_PATH=%q\\nexport LD_LIBRARY_PATH=%q\\n" "$CEF_PATH" "$LD_LIBRARY_PATH"' 2>/dev/null \
        | ${pkgs.gnugrep}/bin/grep -E '^export ' >"$tmp"; then
      mv "$tmp" "$out"
    else
      rm -f "$tmp"
      echo "skiff: could not compute the CEF runtime environment (is ${localPath} built?)" >&2
      exit 1
    fi
  '';

  # 启动器：不带参数 = 把浏览器拉到眼前（已经开着就 focus，没开才新建）；带参数原样透传给
  # skiffd，所以 `skiff <url>` 开那一页、`skiff save <url>` 保存链接（save 不初始化 CEF，
  # 它只是同一支二进制里的另一个子命令）。
  skiff = pkgs.writeShellScriptBin "skiff" ''
    ${resolveBin}
    env="''${XDG_CACHE_HOME:-$HOME/.cache}/skiff/env"
    [ -r "$env" ] || ${envTick}
    . "$env"
    # 直连 TLS 在本机被重置，chromium 不读 http_proxy：代理只能这样给。
    export SKIFF_PROXY="''${SKIFF_PROXY:-http://127.0.0.1:7890}"
    # CEF 的窗口句柄是 X11 Window（niri 的 xwayland-satellite 在 :0）。
    export DISPLAY="''${DISPLAY:-:0}"
    export XDG_RUNTIME_DIR="''${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
    # 存储只有一个写者：守护进程（ADR-0002）。窗口不再自己 open store，而是经 socket 找守护进程；
    # 两个进程同开一个 fjall 会死在 `FjallError: Locked`，而一个丢了窗口的孤儿进程会一直攥着锁，
    # 于是 `Mod+grave` 看起来完全没反应。所以开窗之前先确认守护进程在，不在就这里起它。
    # 只有开窗的路径会起守护进程：`skiff save` 是离线动词，不该为了存一个链接拉起浏览器后端。
    ensureDaemon() {
      # 守护进程是 long-lived 的：换了 release 包之后，旧 daemon（debug 或上一版 release）会继续占着
      # socket，新 daemon 永远起不来——而 daemon 侧的行为（配置 reload/push、delta）正是新代码。
      # 所以连上了还不够，要确认对面就是同一个可执行文件；不是就让它退场，再起新的。
      expected="$("$BIN" exe 2>/dev/null || true)"
      status="$("$BIN" call '{"verb":"status"}' 2>/dev/null || true)"
      if [ -n "$status" ]; then
        pid="$(printf '%s' "$status" | ${pkgs.jq}/bin/jq -r '.pid // empty' 2>/dev/null)"
        exe="$(printf '%s' "$status" | ${pkgs.jq}/bin/jq -r '.exe // empty' 2>/dev/null)"
        if [ -n "$expected" ] && [ -n "$pid" ] && [ "$exe" = "$expected" ]; then return 0; fi
        # 旧 daemon（无 pid/exe 字段）只能按 socket 属主找；ss 在 iproute2 里。
        if [ -z "$pid" ]; then
          pid="$(${pkgs.iproute2}/bin/ss -xlpn 2>/dev/null \
            | ${pkgs.gnugrep}/bin/grep -F 'skiffd.sock' \
            | ${pkgs.gnused}/bin/sed -n 's/.*pid=\([0-9][0-9]*\).*/\1/p' \
            | ${pkgs.coreutils}/bin/head -n 1)"
        fi
        if [ -n "$pid" ]; then
          kill -TERM "$pid" 2>/dev/null || true
          i=0
          while [ "$i" -lt 50 ]; do
            "$BIN" call '{"verb":"status"}' >/dev/null 2>&1 || break
            ${pkgs.coreutils}/bin/sleep 0.1
            i=$((i + 1))
          done
        fi
      fi
      log="''${XDG_STATE_HOME:-$HOME/.local/state}/skiff/daemon.log"
      ${pkgs.coreutils}/bin/mkdir -p "$(dirname "$log")"
      # setsid：守护进程不属于这一次启动——关掉窗口不该把它带走，下一个窗口还要连它。
      setsid "$BIN" run >>"$log" 2>&1 &
      # 等的是"能答一个 verb"，不是"有 socket 文件"：绑定了 socket 但还没开 store 的进程不算就绪。
      i=0
      while [ "$i" -lt 100 ]; do
        "$BIN" call '{"verb":"status"}' >/dev/null 2>&1 && return 0
        ${pkgs.coreutils}/bin/sleep 0.05
        i=$((i + 1))
      done
      # 起不来也不在这里补救：窗口自己会喊（`no daemon is listening on …`，非零退出），
      # 这里只指路到日志。
      echo "skiff: the daemon did not come up on $XDG_RUNTIME_DIR/skiffd.sock; see $log" >&2
      return 1
    }
    # 已经开着就把它拉到眼前，别再开一个：CEF 的窗口在 X11 上没有 WM_CLASS，niri 那边
    # app_id 为空、pid 又是 xwayland-satellite，唯一两边都能认的把手是标题——skiff 自己把
    # 标题写成 "skiff — <页面标题>"（app::window_title）。只在无参数时走这条路：带 URL 是
    # "开这一页"，不该被一个已存在的窗口吞掉。
    # A cargo test run rebuilds target/debug/skiffd **without** the window feature (default = []),
    # quietly turning the browser into a store-only binary: `skiffd window` then answers "unrecognized
    # subcommand" and Mod+grave opens nothing at all. Fail loudly instead of doing nothing.
    probe="$("$BIN" window --help 2>&1 || true)"
    case "$probe" in
      *"unrecognized subcommand"*)
        echo "skiff: $BIN was built without --features window; rebuild it: cargo build -p skiffd --features window --release, or nix build .#skiff" >&2
        exit 1
        ;;
    esac

    if [ "$#" -eq 0 ]; then
      id="$(${pkgs.niri}/bin/niri msg --json windows 2>/dev/null \
        | ${pkgs.jq}/bin/jq -r '[.[] | select(.title | startswith("skiff"))][0].id // empty' 2>/dev/null)"
      if [ -n "$id" ]; then
        ${pkgs.niri}/bin/niri msg action focus-window --id "$id" >/dev/null 2>&1 && exit 0
        # 窗口列在 niri 里却 focus 不到，说明那个进程已经不可用了；继续走到下面重新开。
      fi
      ensureDaemon || true
      exec "$BIN" window
    fi
    case "$1" in
      window|collect|md|save|check|run|cef|call) exec "$BIN" "$@" ;;
      *)
        ensureDaemon || true
        exec "$BIN" window "$@"
        ;;
    esac
  '';
  # URL handler：别的应用里点了个链接，就把它**收进列表**，不弹窗。
  # 一行 closed page + 后台取标题图片；保存动作 detach 到后台立即返回——点链接的应用
  # 不该等一次 nix develop 求值 + 一次离屏渲染。落盘走 skiffd save（ADR-0010）。
  skiffUrl = pkgs.writeShellScriptBin "skiff-url" ''
    [ "$#" -ge 1 ] || exit 2
    log="''${XDG_STATE_HOME:-$HOME/.local/state}/skiff/url.log"
    mkdir -p "$(dirname "$log")"
    # setsid：脱离调用者的会话，父进程（文件管理器/邮件客户端）退出也不会收走这次保存。
    setsid ${skiff}/bin/skiff save "$1" >>"$log" 2>&1 &
    exit 0
  '';
in {
  config.home-manager.users.${user} = {
    imports = [
      ({config, lib, ...}: {
        home.packages = [skiff skiffUrl];

        # 每次 switch 重算一次运行环境：仓里的 devShell 变了，缓存跟着变，不用手动清。
        home.activation.skiff-env = lib.hm.dag.entryAfter ["writeBoundary"] ''
          run ${envTick} || true
        '';

        # 不叫 skiff.desktop 而叫 skiff-url.desktop：它不是应用，是一个动词。
        # NoDisplay：启动器里不出现，只做 http(s) 的协议处理器。
        xdg.dataFile."applications/skiff-url.desktop".text = ''
          [Desktop Entry]
          Type=Application
          Name=skiff
          Comment=save a url into the list as a closed page (no window)
          Exec=${skiffUrl}/bin/skiff-url %u
          MimeType=x-scheme-handler/http;x-scheme-handler/https;
          NoDisplay=true
          Terminal=false
          StartupNotify=false
        '';
        # ~/.config/skiff 不动：里面是用户自己的 config.kdl / local.kdl，
        # 仓库只提供二进制（${localPath}/target），配置归配置文件。
      })
    ];
  };
}

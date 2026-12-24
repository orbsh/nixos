# skiff: 自持渲染器的浏览器（CEF）
# https://github.com/orbsh/skiff
#
# 两种形态由 programs.developMode 决定：
#   · 开发模式：二进制用本地仓的构建产物（先找 `nix build .#skiff` 的 result/bin/skiffd，
#     再回退 cargo 的 target/release/skiffd；debug 产物永不启动），CEF 运行库环境由仓内
#     devShell 算一次缓存到 ~/.cache/skiff/env；
#   · 发布模式：直接用 flake input 的 nix 包（预编译 skiffd + CEF 分发包，wrapper 自带
#     CEF_PATH / LD_LIBRARY_PATH），不依赖本地仓。
#
# 配置不在这边管：仓里的 config.kdl 只是默认配置，实际配置存在数据库（store）里。
{
  config,
  pkgs,
  lib,
  user,
  skiffPackage,
  skiffLocalPath,
  ...
}: let
  developMode = config.programs.developMode;
  localPath = skiffLocalPath;

  buildHint = "nix build .#skiff (or cargo build -p skiffd --features window --release) in ${localPath}";

  # 只认 release；开发模式先本地 cargo 的 target/release（源码改了 rebuild 就该立刻生效），
  # 没 build 过才回退 nix build 的 result/bin/skiffd。debug 产物（缺 window feature）永不启动。
  resolveBin = ''
    BIN=""
    for cand in "${localPath}/target/release/skiffd" "${localPath}/result/bin/skiffd"; do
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

  # 两种形态的起头：开发模式解析本地 release 构建并 source devShell 缓存；
  # 发布模式直接用 store 包里的 skiffd（wrapper 已带 CEF_PATH / LD_LIBRARY_PATH）。
  binSetup =
    if developMode
    then ''
      ${resolveBin}
      env="''${XDG_CACHE_HOME:-$HOME/.cache}/skiff/env"
      [ -r "$env" ] || ${envTick}
      . "$env"
    ''
    else ''
      BIN=${skiffPackage}/bin/skiffd
    '';

  # 启动器：不带参数 = 把浏览器拉到眼前（已经开着就 focus，没开才新建）；带参数原样透传给
  # skiffd，所以 `skiff <url>` 开那一页、`skiff save <url>` 保存链接（save 不初始化 CEF，
  # 它只是同一支二进制里的另一个子命令）。
  skiff = pkgs.writeShellScriptBin "skiff" ''
    ${binSetup}
    # 代理是 store 设置（browserProxy），不再经环境变量传入；在 console setting 面设置。
    # CEF 的窗口句柄是 X11 Window（niri 的 xwayland-satellite 在 :0）。
    export DISPLAY="''${DISPLAY:-:0}"
    # CEF 按 XDG_SESSION_TYPE 选 Ozone 后端：agent/普通 shell 常常没有这个变量，于是掉到 X11，
    # 钉死的 force-device-scale-factor=1 生效（dpr 1.0，页面比 niri spawn 的 Wayland 窗口小一圈）。
    if [ -n "''${WAYLAND_DISPLAY:-}" ]; then
      export XDG_SESSION_TYPE="''${XDG_SESSION_TYPE:-wayland}"
    fi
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
    # app_id 为空、pid 又是 xwayland-satellite，唯一两边都能认的把手是标题——窗口实例号写在
    # 标题里（ADR-0011）：main 是 "skiff — <页面标题>"（无页面时就是 "skiff"），
    # sidecar N 是 "skiff N — <页面标题>"。优先抬 main，没有 main 才退到任一 skiff 窗口。
    # 只在无参数时走这条路：带 URL 是 "开这一页"，不该被一个已存在的窗口吞掉。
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
        | ${pkgs.jq}/bin/jq -r '([.[] | select(.title == "skiff" or (.title | startswith("skiff — ")))][0] // [.[] | select(.title | startswith("skiff"))][0]).id // empty' 2>/dev/null)"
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
  # 不该等一次启动准备（开发模式要算 devShell 环境）+ 一次离屏渲染。落盘走 skiffd save（ADR-0010）。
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
        home.packages = [skiff skiffUrl] ++ (if developMode then [] else [skiffPackage]);

        # 开发模式：每次 switch 重算一次运行环境（仓里的 devShell 变了，缓存跟着变）。
        # 发布模式的 skiffd 由 store 包自带环境，不需要这一步。
        home.activation.skiff-env = lib.hm.dag.entryAfter ["writeBoundary"] (
          if developMode then ''
            run ${envTick} || true
          '' else ""
        );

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
        # 文件打开器：pdf/epub/md 的默认打开方式是 skiff。双击文件把地址交给 `skiff`，
        # `/window_open` 按文档路由（pdf/epub 进 reader，md 当普通页加载）。与 skiff-url 分开：
        # 那个是「收进列表不弹窗」的动词，这个是开窗看文件的应用。
        xdg.dataFile."applications/skiff.desktop".text = ''
          [Desktop Entry]
          Type=Application
          Name=skiff
          Comment=open a document in skiff
          Exec=${skiff}/bin/skiff %u
          MimeType=application/pdf;application/epub+zip;text/markdown;
          NoDisplay=true
          Terminal=false
          StartupNotify=false
        '';
        # 配置不在 nixos 侧部署：仓内 config.kdl 只是默认配置，实际配置存在数据库里。
        #
        # 守护进程看管：skiffd 是 store 与 verb socket 的唯一写者，由 systemd user 单元常驻；
        # `skiff run` 走与窗口启动相同的 binSetup（开发模式本地 release、发布模式 store wrapper，
        # 并带上 CEF 运行环境）。启动器的 ensureDaemon 仍保留为兜底：单元未启用或 socket 不存在时
        # 仍可在开窗时按需拉起，守护进程已在则会直接复用。
        systemd.user.services.skiffd = {
          Unit = {
            Description = "skiffd — skiff store and verb daemon";
            PartOf = ["graphical-session.target"];
            After = ["graphical-session.target"];
          };
          Service = {
            Type = "exec";
            ExecStart = "${skiff}/bin/skiff run";
            Restart = "on-failure";
            RestartSec = "5s";
            # The store opens files per page and the window's session restore pushes past the
            # systemd user default soft limit (1024) — the daemon died with EMFILE right after
            # the window registered. The hard limit is 524288; give the soft limit real room.
            LimitNOFILE = 65536;
          };
          Install = {
            WantedBy = ["graphical-session.target"];
          };
        };
      })
    ];
  };
}

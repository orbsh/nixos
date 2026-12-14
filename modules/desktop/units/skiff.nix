# skiff: 自持渲染器的浏览器（CEF），mudra 的继任者
# https://github.com/orbsh/skiff
#
# 部署形态与 mudra 一致：仓库符号链接到 ~/.config/skiff（developMode 下指向本地 git，
# 改代码即生效），二进制是仓内 cargo 产物（release 优先、debug 回退）。
#
# 与 mudra 的关键差别：skiff 直接链接 libcef.so，运行时要有 CEF 分发包在
# LD_LIBRARY_PATH 上。那套环境是 skiff 仓的 devShell 提供的（flake.nix 里按本机
# nixpkgs 钉好的 glib/gtk3/NSS/X11/ALSA/gbm/libglvnd），所以启动器走 `nix develop`
# 取环境再 exec——环境只在这一处定义，不在这里抄一份库清单（抄了就会和 flake 漂移）。
# 代价是一次性 ~1s 的 shell 求值；浏览器不是按毫秒计的操作。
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
    then "cargo build --release in ${localPath}"
    else "skiff binaries are not packaged in the store snapshot (desktop workstations run developMode)";

  # 产物在仓库自己的 target/ 下，**不走** ~/.config/skiff：那是 skiff 的配置目录
  # （config.kdl/local.kdl 住在里面），把它链去仓库会把用户配置盖掉。
  resolveBin = ''
    BIN=""
    for profile in release debug; do
      cand="${localPath}/target/$profile/skiffd"
      if [ -x "$cand" ]; then BIN="$cand"; break; fi
    done
    [ -n "$BIN" ] || { echo "skiffd: no binary — ${buildHint}" >&2; exit 1; }
  '';

  # 启动器：一个窗口（默认 about:blank）。参数原样透传给 skiffd，所以
  # `skiff <url>` 直接开那一页，`skiff save <url>` 也能用（save 不初始化 CEF，
  # 它只是同一支二进制里的另一个子命令）。
  skiff = pkgs.writeShellScriptBin "skiff" ''
    ${resolveBin}
    # 直连 TLS 在本机被重置，chromium 不读 http_proxy：代理只能这样给。
    export SKIFF_PROXY="''${SKIFF_PROXY:-http://127.0.0.1:7890}"
    # CEF 的窗口句柄是 X11 Window（niri 的 xwayland-satellite 在 :0）。
    export DISPLAY="''${DISPLAY:-:0}"
    export XDG_RUNTIME_DIR="''${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
    if [ "$#" -eq 0 ]; then
      exec ${pkgs.nix}/bin/nix develop "path:${localPath}" --command "$BIN" window
    fi
    case "$1" in
      window|collect|md|save|check|run|cef)
        exec ${pkgs.nix}/bin/nix develop "path:${localPath}" --command "$BIN" "$@"
        ;;
      *)
        exec ${pkgs.nix}/bin/nix develop "path:${localPath}" --command "$BIN" window "$@"
        ;;
    esac
  '';
in {
  config.home-manager.users.${user} = {
    imports = [
      ({config, lib, ...}: {
        home.packages = [skiff];
        # ~/.config/skiff 不动：里面是用户自己的 config.kdl / local.kdl，
        # 仓库只提供二进制（${localPath}/target），配置归配置文件。
      })
    ];
  };
}

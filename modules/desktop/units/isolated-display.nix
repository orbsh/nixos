# isolated-display: 给 AI/脚本测试用的无头隔离显示（wayland=sway headless，x11=Xvfb）。
# 被测程序开在会话自己的 WAYLAND_DISPLAY/DISPLAY 里：不抢焦点、不进用户 niri 工作区，
# 截图由会话自己的显示给（grim / ImageMagick import）。会话临时：isolated-display
# up/run/spawn/shot/down 管，不常驻任何服务。
# 落点 desktop 域 full 档：只有做桌面测试的工作站需要，且整套包都在图形栈上。
{ lib, pkgs, ... }:
let
  tools = [
    pkgs.sway
    pkgs.grim
    pkgs.wtype
    pkgs.wlrctl
    pkgs.xvfb
    pkgs.xdotool
    pkgs.imagemagick
  ];

  isolated-display = pkgs.writeShellScriptBin "isolated-display" ''
    export PATH=${lib.makeBinPath tools}:$PATH
    exec ${pkgs.python3}/bin/python3 ${../assets/isolated-display/isolated-display.py} "$@"
  '';
in {
  environment.systemPackages = [ isolated-display ];
}

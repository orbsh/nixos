# 通知点击 → 跳回发起处（独立单元，只依赖 niri）
#
# 分层：本单元只认 niri 窗口。哪个工具想跳到自己的内部（herdr 的 pane/workspace、
# 将来的 zellij/tmux 会话……），在自己的模块里往 ~/.config/notify-jump/providers/
# 放一个文件即可，核心按文件名顺序问，第一个命中即用：
#
#   resolve_env(env) -> target | None   从环境认出「这条通知来自我这里」
#   focus(target)    -> bool            执行内部跳转
#
# 三方分工：notify-send 包装只补动作和 hint（发完即退）；notifyd.py 监听总线上的
# ActionInvoked 决定点了跳哪；jump.py 执行窗口级跳转并分发 provider。
{ pkgs, lib, ... }:
let
  # PATH 上的 `notify-send`：补 default 动作 + x-jump-target hint；调用方自带
  # -A、或解析不到目标时完全透传。
  notifyCli = pkgs.writeShellScriptBin "notify-send" ''
    export NOTIFY_REAL=${pkgs.libnotify}/bin/notify-send
    exec ${pkgs.python3}/bin/python3 ${../assets/notify-jump/notify-send-wrapper.py} "$@"
  '';

  # 守护进程要 BecomeMonitor + GLib 主循环：dbus-python + PyGObject。
  notifyPython = pkgs.python3.withPackages (ps: [ ps.dbus-python ps.pygobject3 ]);
in {
  home.packages = [ notifyCli ];

  xdg.configFile = {
    "notify-jump/lib.py".source = ../assets/notify-jump/lib.py;
    "notify-jump/jump.py".source = ../assets/notify-jump/jump.py;
    "notify-jump/notify_send.py".source = ../assets/notify-jump/notify_send.py;
    "notify-jump/notifyd.py".source = ../assets/notify-jump/notifyd.py;
  };

  # 常驻监听会话总线（BecomeMonitor 只读）。它不产生通知，只在点击时跳。
  systemd.user.services.notify-jumpd = {
    Unit = {
      Description = "Jump to the notification source when a toast is clicked";
      After = [ "graphical-session.target" ];
    };
    Service = {
      ExecStart = "${notifyPython}/bin/python3 ${../assets/notify-jump/notifyd.py}";
      Restart = "always";
      RestartSec = 3;
    };
    Install.WantedBy = [ "default.target" ];
  };

  # jump.py 的改动（新增目标形状如 open:<path>）不换掉 notifyd.service 的单元定义，
  # systemd 不会重启它；而 Python 在启动时已 import 旧模块，不重启就一直是旧行为。
  # 每次 switch 后按需重启，别让新点击行为要等下次登录才生效。
  home.activation.notifyJumpRestartAfterSwitch =
    lib.hm.dag.entryAfter [ "reloadSystemd" ] ''
      if ${pkgs.systemd}/bin/systemctl --user is-active --quiet notify-jumpd.service; then
        ${pkgs.systemd}/bin/systemctl --user restart notify-jumpd.service || true
      fi
    '';
}
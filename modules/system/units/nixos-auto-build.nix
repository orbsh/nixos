# 定时更新 flake inputs 并构建系统闭包（只产出 result + 报告，不激活）
#
# 与上游 system.autoUpgrade 的分工：那个模块在 flake 模式下传的 `--upgrade` 是
# no-op（只作用于 channel），`--refresh` 也不动 flake.lock，所以更新不到 nixpkgs；
# 且 operation 只有 switch/boot，没有「只 build」。这里拆成显式两步：
#   nix flake update  ->  nh os build .#<host> --out-link result
# 报告落 reportDir 的 Markdown，构建成功且有变化（或失败）时发一条可点击通知：
# 点击由 notify-jump 的 `open:<path>` 目标用默认应用打开报告（本机 .md 归 skiff）。
#
# 在仓库属主身份下运行（nix flake update 要改写工作树里的 flake.lock）。
# 本机 dns/代理：flake 抓取走 config.proxy.address，因此 HTTP(S)_PROXY 从它来。
{ config, lib, pkgs, user, systemName, ... }:

let
  cfg = config.nix.autoBuild;
  proxyEnv = lib.optionalAttrs (config.proxy.address != null) {
    http_proxy = config.proxy.address;
    https_proxy = config.proxy.address;
    all_proxy = config.proxy.address;
    HTTP_PROXY = config.proxy.address;
    HTTPS_PROXY = config.proxy.address;
    ALL_PROXY = config.proxy.address;
  };
in {
  options.nix.autoBuild = {
    enable = lib.mkEnableOption "daily flake input update + system build with Markdown report (no activation)";

    repoDir = lib.mkOption {
      type = lib.types.str;
      default = "/home/${user}/Configuration/nixos";
      description = "配置仓库目录；flake.lock 在此被 nix flake update 改写。";
    };

    runAs = lib.mkOption {
      type = lib.types.str;
      default = user;
      description = "运行用户（须拥有 repoDir）。";
    };

    dates = lib.mkOption {
      type = lib.types.str;
      default = "05:30";
      description = "systemd OnCalendar 表达式。";
    };

    update = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = "先运行 nix flake update 再构建；false = 只按当前 flake.lock 构建。";
    };

    reportDir = lib.mkOption {
      type = lib.types.str;
      default = "/home/${user}/.local/state/nixos-auto-build";
      description = "报告目录：每次一份 <时间>.md 与 .log，latest.md 指向最新一份。";
    };
  };

  config = lib.mkIf cfg.enable {
    systemd.services.nixos-auto-build = {
      description = if cfg.update
        then "Update flake inputs, build NixOS config, write report (no switch)"
        else "Build NixOS config from current flake.lock, write report (no switch)";
      after = [ "network-online.target" ];
      wants = [ "network-online.target" ];
      path = with pkgs; [ nix nh git coreutils python3 ];
      environment = proxyEnv;
      serviceConfig = {
        Type = "oneshot";
        User = cfg.runAs;
        WorkingDirectory = cfg.repoDir;
        # flake update + 可能的大规模重构建；默认 90s 不够
        TimeoutStartSec = "4h";
      };
      script = ''
        exec ${pkgs.python3}/bin/python3 ${../assets/nixos-auto-build.py} \
          --repo ${lib.escapeShellArg cfg.repoDir} \
          --host ${lib.escapeShellArg systemName} \
          --report-dir ${lib.escapeShellArg cfg.reportDir} \
          --notify-bin ${lib.escapeShellArg "/etc/profiles/per-user/${cfg.runAs}/bin/notify-send"}${lib.optionalString (!cfg.update) " --skip-update"}
      '';
    };

    systemd.timers.nixos-auto-build = {
      description = "Daily NixOS flake update + build timer";
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnCalendar = cfg.dates;
        Persistent = true;
        RandomizedDelaySec = "30m";
      };
    };
  };
}

# 团队工作站域
{ inputs, user, lib, dataDir, ... }:

{
  # 域级 imports：自动应用到所有成员节点
  imports = [
    ../../profiles/workstation.nix
  ];

  # 成员：master
  "orbit" = {
    user = "master";
    hostname = "workstation";
    #desktop.theme = "flexoki-light";
    desktop.theme = "gruvbox-light";
    # 开发模式（符号链接到本地 git）：只有 orbit；team-alice / team-bob 不设，走默认发布模式
    programs.developMode = true;
    imports = [
      inputs.disko.nixosModules.disko
      ./orbit/hardware.nix
      ./orbit/disk.nix
      ./orbit/wireguard.nix
      ./orbit/wifi-mt7925.nix
      ./orbit/netbird.nix
      ./orbit/intranet-dns.nix
      ./wanxiang.nix
      ./nushell.nix
      ./herdr.nix
      # ../../modules/legacy/dev/units/emacs.nix  # 默认禁用，需时取消注释
      (import ../../libs/registries-gen.nix {
        inherit lib;
        runtime = "podman";
        registriesData = import ./registries.nix;
      })
    ];

    # orbit 主场景「五笔为主、拼音兜底」：启用 wubi86（带拼音反查）+ 保留 rime-ice 拼音
    # 本地模式（localPath 优先于 src 默认远端地址）
    rime.wubi.enable = true;
    rime.wubi.localPath = "/home/${user}/data/rime-wubi";

    # 用户级环境变量（仅对 orbit 节点的 master 用户生效）
    home-manager.users.${user}.home.sessionVariables.PREFER_ALT = "1";

    # orbit 单独：KDL 配置源目录 + 规则数据目录指向本机数据目录（configDir 不落默认 ~/.config）
    # ladder 仓库已迁移新布局：config/（KDL 源）+ assets/（.srs），见仓库 README
    services.singbox = {
      configDir = "/home/${user}/data/singbox/config";
      ruleDir = "/home/${user}/data/singbox/assets";
    };
    services.ferron = {
      dataDir = "/home/${user}/pub/Assets";
    };

    # 每天定时更新 flake inputs 并构建（只产出 result + 报告，不激活）
    # flake 属性名由 builder 注入的 systemName 给出，不用手写
    nix.autoBuild.enable = true;
    nix.autoBuild.dates = "09:00";
    nix.autoBuild.update = false; # 只按当前 flake.lock 构建，不跑 nix flake update
  };
  # 成员 1：Alice
  "team-alice" = {
    user = "alice";
    hostname = "alice-ws";
    imports = [
      inputs.disko.nixosModules.disko
      ./alice/hardware.nix
    ];
  };

  # 成员 2：Bob
  "team-bob" = {
    user = "bob";
    hostname = "bob-ws";
    imports = [
      inputs.disko.nixosModules.disko
      ./bob/hardware.nix
    ];
  };
}

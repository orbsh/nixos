{ pkgs, ... }: {
  imports = [
    ./vivaldi.nix          # 浏览器：Vivaldi + Chromium + 缩放修复
    ./blender.nix          # Blender：官方包，不带插件管理
    ./rustdesk.nix         # 远程桌面：GitHub 预编译二进制
    ./kde-qt-theme.nix     # KDE/Qt 配色：Dolphin 等 Qt 应用（跟随 desktop.theme）
  ];

  environment.systemPackages = with pkgs; [

    # 媒体
    #smplayer

    # 创作
    krita           # 数字绘画（KDE 应用，但 nixpkgs 只提供顶层属性，不在 kdePackages 子集里）
    # blender

    # 阅读
    # calibre              # 暂时禁用
    # gtk2 dependency is unused since 9.4.0: nixpkgs commit 133a1659 removes it, but the
    # pinned nixos-unstable rev predates it. Drop this override once the pin includes that commit.
    onlyoffice-desktopeditors
    kdePackages.okular   # PDF 注释/表单
    foliate         # 电子书阅读

    # 文件管理 / GUI 编辑器（临时应急；主编辑器 nvim）
    kdePackages.dolphin
    kdePackages.ark        # 压缩包管理（默认关联）
    peazip                 # 压缩包管理（对照用，选型定下来后删其一）
    kdePackages.filelight  # 磁盘占用
    zed-editor

    # 工具
    yt-dlp        # 视频/音频下载器
    ddgr          # DuckDuckGo 命令行搜索

    # 浏览器
    #firefox

    # 以下按需取消注释：
    # lapce
    # bruno           # API 客户端
    # penpot-desktop
  ];

  # 移除工作站默认包集（含 nano 等），仅安装显式声明的包
  environment.defaultPackages = [];

  nixpkgs.config.allowUnfreePredicate = pkg:
    builtins.elem (pkg.pname or "") [
      # "wps-office"        # 已移除
    ];
}

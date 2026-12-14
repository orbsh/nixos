# gloss —— 浮动小窗（把一份东西按内容类型丢进对应的工具里改）
#
# 类型只看头部：图片 → satty 批注，文本 → nvim，其余二进制 → nu（内容装进 $file_content）。
# 数据来源默认是剪贴板（文本 / text/uri-list / 截图给的那张 image/png），也可以直接给路径。
#
# 归属：niri 级桌面工具，作为 Home Manager 单元引入（core.nix 的 HM imports）。
# 窗口几何由脚本自己摆（place：置浮动 + 尺寸 + 位置），niri 侧只需要「开窗即浮动」
# 的窗口规则和一把启动键，都在 assets/niri/config.kdl。
# 配置/运行态：~/.config/gloss/config.kdl（本仓）、$XDG_STATE_HOME/gloss/（自动生成）。
{ pkgs, ... }:
let
  # KDL 是配置格式，解析交给 kdl-py；系统 python 里那份不受我们控制，单独封一个。
  python = pkgs.python3.withPackages (ps: [ ps.kdl-py ]);

  # 整目录一个 derivation（目录源与同目录下的单文件条目会打架，同 picker）。
  # 入口必须兜住两件事：
  #   1) 快捷键经 niri 的 spawn/spawn-sh 拉起，PATH 未必含 python 依赖 —— 解释器用构建期绝对路径；
  #   2) 脚本内部要调 niri / wl-paste / notify-send / 图片编辑器 / magick，把它们前置进 PATH，
  #      不靠调用方环境（satty 与 magick 是默认配置里的那两个，换编辑器时那份得自己装在 profile 里）。
  gloss = pkgs.runCommand "gloss" { } ''
    mkdir -p $out
    cp ${../assets/gloss}/cli.py ${../assets/gloss}/config.py ${../assets/gloss}/niri.py $out/
    cp ${../assets/gloss}/config.kdl $out/config.kdl
    cat > $out/run <<'RUN'
    #!/bin/sh
    PATH=${pkgs.niri}/bin:${pkgs.wl-clipboard}/bin:${pkgs.libnotify}/bin:${pkgs.satty}/bin:${pkgs.imagemagick}/bin:$PATH
    export PATH
    exec ${python}/bin/python3 "$(dirname "$0")/cli.py" "$@"
    RUN
    chmod +x $out/run
  '';
in
{
  # 整个目录是符号链接（跟着本仓走）：改配置改这里再 switch。
  xdg.configFile."gloss" = {
    recursive = true;
    source = gloss;
  };

  # 也给终端一个 `gloss` 入口：调试/自己另绑快捷键都用得上，`gloss 图片.png` 也能直接开。
  home.packages = [
    (pkgs.writeShellScriptBin "gloss" ''
      exec ${gloss}/run "$@"
    '')
  ];
}

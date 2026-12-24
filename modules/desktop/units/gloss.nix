# gloss —— 浮动小窗（把剪贴板里的东西交给按内容选中的工具）
#
# 剪贴板里是「文件」（text/uri-list）→ nu，路径进 $clip（列表）；是「直接复制的内容」→
# 看头部字节：图片 → satty 批注，文本 → nvim，认不出来的内容本身也进 $clip。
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

  # satty 的文本批注：不配 family 时主字体是二进制里内嵌的 Roboto，默认 fallback 表为空，
  # 中文经 IME 提交后没有字形可画（显示空白/方块）。补上 Noto Sans CJK 作后备，拉丁字母仍走 Roboto。
  xdg.configFile."satty/config.toml".text = ''
    [font]
    fallback = ["Noto Sans CJK SC"]
  '';

  # 也给终端一个 `gloss` 入口：调试/自己另绑快捷键都用得上，`gloss 图片.png` 也能直接开。
  home.packages = [
    (pkgs.writeShellScriptBin "gloss" ''
      exec ${gloss}/run "$@"
    '')
  ];
}

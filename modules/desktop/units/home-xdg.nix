{ config, pkgs, ... }:

# 定义默认应用程序变量
let
  # 媒体播放器
  mediaPlayer = "mpv.desktop";

  # 归档管理器（KF6 的 desktop id 是反向域名）
  archiver = "org.kde.ark.desktop";

  # 图像查看器
  imageViewers = "org.nomacs.ImageLounge.desktop";

  # 文本编辑器
  textEditor = "nvim.desktop";

  # 浏览器
  browser = "vivaldi-stable.desktop";

  # 网址协议交给 skiff（收进列表，不弹窗），desktop 项由 desktop/units/skiff.nix 装；
  # mudra 的处理器仍装着、只是不再是默认（过渡期按名字可以叫回来）。
  # 本地 .html 与 mailto 仍归 browser。
  urlHandler = "skiff-url.desktop";

  # 电子书阅读器
  ebookReader = "com.github.johnfactotum.Foliate.desktop";

  # PDF 阅读器
  pdfReader = "com.github.johnfactotum.Foliate.desktop";

  # 办公软件
  libreOfficeWriter = "libreoffice-writer.desktop";
  libreOfficeCalc = "libreoffice-calc.desktop";
  libreOfficeImpress = "libreoffice-impress.desktop";
in
{
  # 禁用 xdg-user-dirs-update 自动更新，防止根据 locale 创建中文目录
  xdg.configFile."user-dirs.conf".text = ''
    enabled=False
  '';
  xdg = {
    enable = true;

    userDirs = {
      enable        = true;
      createDirectories = true;
      documents  = "${config.home.homeDirectory}/Documents";
      download   = "${config.home.homeDirectory}/Downloads";
      pictures   = "${config.home.homeDirectory}/Pictures";
      videos     = "${config.home.homeDirectory}/Videos";
      music      = "${config.home.homeDirectory}/Music";
      desktop    = "${config.home.homeDirectory}/Desktop";
      templates  = "${config.home.homeDirectory}/Templates";
      publicShare = "${config.home.homeDirectory}/pub";
    };

    mimeApps = {
      enable = true;
      defaultApplications = {
        # PDF 文档
        "application/pdf"       = pdfReader;

        # 目录
        "inode/directory"       = "org.kde.dolphin.desktop";

        # 图像文件
        "image/png"             = imageViewers;
        "image/jpeg"            = imageViewers;
        "image/gif"             = imageViewers;
        "image/svg+xml"         = imageViewers;
        "image/webp"            = imageViewers;

        # 视频文件
        "video/mp4"             = mediaPlayer;
        "video/mkv"             = mediaPlayer;
        "video/avi"             = mediaPlayer;
        "video/x-msvideo"       = mediaPlayer;
        "video/mpeg"            = mediaPlayer;
        "video/quicktime"       = mediaPlayer;
        "video/x-ms-wmv"        = mediaPlayer;
        "video/x-flv"           = mediaPlayer;
        "video/x-matroska"      = mediaPlayer;
        "video/webm"            = mediaPlayer;

        # 音频文件
        "audio/mp3"             = mediaPlayer;
        "audio/wav"             = mediaPlayer;
        "audio/flac"            = mediaPlayer;
        "audio/ogg"             = mediaPlayer;
        "audio/mpeg"            = mediaPlayer;
        "audio/x-m4a"           = mediaPlayer;

        # 文档和网页
        "text/html"             = browser;
        "text/plain"            = textEditor;
        "text/markdown"         = textEditor;
        "application/epub+zip"  = ebookReader;
        "application/vnd.oasis.opendocument.text" = libreOfficeWriter;
        "application/vnd.oasis.opendocument.spreadsheet" = libreOfficeCalc;
        "application/vnd.oasis.opendocument.presentation" = libreOfficeImpress;
        "application/msword" = libreOfficeWriter;
        "application/vnd.ms-excel" = libreOfficeCalc;
        "application/vnd.ms-powerpoint" = libreOfficeImpress;

        # 网址协议
        "x-scheme-handler/http" = urlHandler;
        "x-scheme-handler/https"= urlHandler;
        "x-scheme-handler/mailto" = browser;

        # 归档文件。类型名取 shared-mime-info 实际产出的（.tar.gz 是 x-compressed-tar、
        # .gz 是 application/gzip，老的 x-* 名同时保留以覆盖旧文件）；x- 前缀的 tar 变体
        # 各自是独立类型，漏一个就双击无动作。清单对齐 Ark 声明的格式，.deb/.rpm/.iso/
        # appimage 归各自应用，不放这里。
        # 容器
        "application/zip"                     = archiver;
        "application/x-tar"                   = archiver;
        "application/x-compressed-tar"        = archiver;
        "application/x-bzip-compressed-tar"   = archiver;
        "application/x-bzip2-compressed-tar"  = archiver;
        "application/x-xz-compressed-tar"     = archiver;
        "application/x-lzma-compressed-tar"   = archiver;
        "application/x-lz4-compressed-tar"    = archiver;
        "application/x-lzip-compressed-tar"   = archiver;
        "application/x-zstd-compressed-tar"   = archiver;
        "application/x-tarz"                  = archiver;
        "application/x-7z-compressed"         = archiver;
        "application/vnd.rar"                 = archiver;
        "application/x-rar"                   = archiver;
        "application/x-archive"               = archiver;

        # 单文件压缩（Ark 解压出原文件）
        "application/gzip"                    = archiver;
        "application/x-gzip"                  = archiver;
        "application/x-bzip2"                 = archiver;
        "application/x-bzip"                  = archiver;
        "application/x-xz"                    = archiver;
        "application/x-lzma"                  = archiver;
        "application/x-lz4"                   = archiver;
        "application/x-lzip"                  = archiver;
        "application/zstd"                    = archiver;
      };
    };
  };

  # 环境变量（仅桌面：BROWSER 指向 GUI 浏览器）
  # EDITOR / VISUAL / PAGER 已移至 system/units/home-base.nix（全环境通用）
  # xdg-open 的 $BROWSER 分支直接执行 `$BROWSER <url>`，不看 mimeapps：指向 skiff-url 才能
  # 让「别的应用里点链接」收进 skiff 的列表，而不是另开一个 Vivaldi。
  home.sessionVariables = {
    BROWSER     = "skiff-url";
  };
}

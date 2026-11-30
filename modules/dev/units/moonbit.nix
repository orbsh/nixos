# MoonBit 工具链（moon / moonc / moonfmt / mooninfo / moonrun / moon-lsp）
# https://www.moonbitlang.com
#
# 用社区 overlay（moonbit-community/moonbit-overlay，MIT）：它把每个快照做成版本化包
# （moonbit-bin.latest / .nightly / "v1.0.0-rc1+3c0520448+ccd306a"），二进制从该仓的
# GitHub releases 取，core 标准库在构建期预编译好（llvm + wasm-gc 两个后端），并带
# moon-lsp / moon-ide 的 wrapper。上游 cli.moonbitlang.com 只发 latest / nightly 别名
# （带版本号的目录一律 403），自己打包只能钉 hash 而钉不住版本，所以走 overlay。
{ pkgs, inputs, ... }: {
  # overlay 基于本仓的 nixpkgs（final）做 ELF 修补与运行时依赖，与 rust-overlay 同一套做法
  nixpkgs.overlays = [ inputs.moonbit-overlay.overlays.default ];

  environment.systemPackages = [
    # latest = overlay 当前锁定的快照（版本由 flake.lock 里 overlay 的 rev 决定，
    # nix flake update 即跟到上游最新）。
    # 要钉某个具体版本，换成 pkgs.moonbit-bin."v1.0.0-rc1+3c0520448+ccd306a"（引号必留）。
    pkgs.moonbit-bin.latest
  ];
}
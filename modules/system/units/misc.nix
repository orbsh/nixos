# 杂项工具：从 base.nix 拆分出来的一堆互不同类的补充工具——终端增强、通用编辑器、
# 诊断、网络、文件处理、监控。由 system/core.nix 引入 = 每个 host 都有；
# 层级意义上的 extra 是 system/extra.nix，与这个单元无关。
{ pkgs, ... }: {
  # moli：面向 agent 的 headless 浏览器，全 host 基础工具
  imports = [./moli.nix];

  # ── 工具 ─────────────────────────────────────────────
  environment.systemPackages = with pkgs; [
    # 终端增强
    glow        # markdown 渲染
    skim        # 模糊选择器（herdr open-project picker）

    # 编辑器（访客/root 可用）
    neovim      # 通用编辑器，各机器均有

    # ── 诊断工具 ──────────────────────────────────────
    strace      # 系统调用追踪
    tcpdump     # 网络抓包
    lsof        # 列出打开文件
    bubblewrap  # 轻量沙箱 (bwrap)，unshare 用户态封装

    # ── 网络工具 ──────────────────────────────────────
    websocat    # WebSocket CLI
    iproute2    # ip/ss 等网络管理
    net-tools   # ifconfig/netstat（传统工具）
    iputils     # ping 等
    traceroute  # 路由追踪
    mtr         # traceroute + ping 实时诊断

    # ── 文件处理 ──────────────────────────────────────
    patch       # 补丁应用
    zip         # 压缩

    # ── 存储与数据库 ──────────────────────────────────
    s3fs        # S3 文件系统挂载
    sqlite      # SQLite CLI

    # ── 系统监控 ──────────────────────────────────────
    htop        # 交互式进程查看器
    bottom      # 跨平台系统监控 (btm)
  ];
}

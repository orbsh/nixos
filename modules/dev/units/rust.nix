{ pkgs, inputs, user, ... }:
let
  prebuilt = import ../../../libs/prebuilt.nix { inherit pkgs; lib = pkgs.lib; };
  # —— crate 预热清单：源于 ~/data/docker.io/xy/hub.yaml 的 stacks:rust ——
  # 对齐容器 rust.nu 中 `rust prefetch --stack [experimental frontend ui-leptos
  #   cli codec error meta utils regex parser collections http logging data
  #   storage async concurrency web ecs wasm script system]` 的集合，即 hub.yaml
  # 全量 rust 库栈 crate。新项目直接可用这些 crate，无需现场下载。
  # 改动 hub.yaml 时在此同步（可比对 rust.nu 的 prefetch 调用）。
  rustStackCrates = [
    # experimental
    "dumpster"
    # frontend
    "wasm-bindgen" "wasm-bindgen-futures" "wasm-logger" "gloo-net" "web-sys"
    # ui-leptos
    "leptos" "wee_alloc" "wasm-pack"
    # cli
    "clap" "figment" "knuffel" "tempdir"
    # codec
    "rkyv" "serde" "serde_derive" "typetag" "serde_with" "serde_json_path"
    "serde_json" "postcard" "serde_cbor" "schemars" "serde_yaml" "serde-kdl2"
    "kdl" "toml"
    # error
    "snafu" "anyhow" "thiserror"
    # meta
    "proc-macro2" "syn" "quote" "macro_rules_attribute"
    # utils
    "linkme" "jiff" "bumpalo" "short-uuid" "time" "rand"
    # regex
    "regex" "regex-syntax" "regex-automata"
    # parser
    "nom" "minijinja" "bon" "indoc" "itertools" "derive_more"
    # collections
    "nutype" "dashmap" "indexmap" "maplit" "arc-swap" "bitflags" "num"
    # http
    "url" "reqwest" "scraper" "markdown"
    # logging
    "tracing" "tracing-subscriber" "tracing-serde" "tracing-wasm"
    # data
    "polars" "nalgebra" "linfa" "burn" "plotlars"
    # storage
    "slatedb" "fjall"
    # async
    "tokio" "tokio-util" "tokio-tungstenite" "smol" "async-compat"
    "futures" "futures-util" "async-stream" "async-trait" "async-fs" "apalis"
    # concurrency
    "rayon" "crossbeam" "parking_lot"
    # web
    "axum" "axum-extra" "async-graphql" "async-graphql-axum" "sqlx"
    # ecs
    "specs"
    # wasm
    "wasmtime" "wasmi"
    # script
    "pyo3" "steel-core" "steel-repl"
    # system
    "notify" "listenfd" "libc" "mimalloc"
  ];

  # 哑工程 Cargo.toml：把所有 crate 声明为依赖，cargo fetch 即灌入 ~/.cargo/registry 缓存。
  prewarmCargoToml = builtins.concatStringsSep "\n" (
    [ "[package]"
      "name = \"crate-prewarm\""
      "version = \"0.1.0\""
      "edition = \"2021\""
      ""
      "[dependencies]"
    ]
    ++ map (c: "${c} = \"*\"") rustStackCrates
    ++ [ "" ]
  );

  # 稳定工具链（共享给 systemPackages 与预热服务）
  rustToolchain = pkgs.rust-bin.stable.latest.default.override {
    extensions = [ "rust-src" "rust-analyzer" ];
    targets = [
      "x86_64-unknown-linux-musl"
      "wasm32-wasip1" "wasm32-wasip2" "wasm32-unknown-unknown"
    ];
  };
in {
  # 用 oxalica/rust-overlay 的 rust-bin 提供带 wasm 目标的工具链
  # （对齐 ~/data/docker.io/xy/images/core/rust.nu 的 rustup 方案，但避免 rustup 的
  #   rust-analyzer wrapper 遮蔽 nixpkgs 二进制导致的无限递归坑）
  #
  # distRoot 指向国内镜像（FOD 固定 hash，不影响可复现性）：
  #   rust-overlay 默认从 static.rust-lang.org 直连下载，国内慢/卡。
  #   用 mkRustBin 构造带镜像 distRoot 的 rust-bin overlay。
  #   镜像实测速度（下载 rust-std wasm32 21MB）：
  #     rsproxy.cn          ~5.5MB/s（307 重定向到 CDN，最快）
  #     清华 rustup          ~3.0MB/s
  #     USTC rust-static     ~2.4MB/s
  nixpkgs.overlays = [
    (final: prev: {
      rust-bin = inputs.rust-overlay.lib.mkRustBin {
        distRoot = "https://rsproxy.cn/dist";
      } final;

      # trunk：nixpkgs 的 by-name 定义是 buildRustPackage（纯源码编译），
      # 二进制 cache miss 时就触发全量 crate 树编译，慢。改用 GitHub release
      # 的 musl 静态二进制（单文件、无运行时依赖，无需 autoPatchelfHook）。
      # 版本须与 nixpkgs 保持同步升级（trunk-rs/trunk releases）。
      trunk = prebuilt.mkPrebuilt {
        pname = "trunk";
        version = "0.22.3";
        src = {
          url = "https://github.com/trunk-rs/trunk/releases/download/v0.22.3/trunk-x86_64-unknown-linux-musl.tar.gz";
          hash = "sha256-jCrORteqw4UJb+5+aQUEemtEm3kXAx8rkemhyvQ3uCc=";
        };
        stdenv = final.stdenvNoCC;
        dontBuild = true;
        dontStrip = true;
        # tar 顶层是单文件，默认 unpackPhase 检查"产出目录"会失败，显式解包
        unpackPhase = ''
          runHook preUnpack
          mkdir src && cd src
          tar xzf $src
          cd ..
          sourceRoot=src
          runHook postUnpack
        '';
        install = ''
          runHook preInstall
          install -Dm755 trunk $out/bin/trunk
          runHook postInstall
        '';
        updateScript = "trunk";

        meta = with final.lib; {
          homepage = "https://github.com/trunk-rs/trunk";
          description = "Build, bundle & ship your Rust WASM application to the web";
          license = licenses.asl20;
        };
      };
    })
  ];

  environment.systemPackages = with pkgs; [
    # 工具链：stable + 组件 + wasm/musl 目标（无需 rustup）
    rustToolchain

    # nightly 工具链（按需使用，仅 host target）
    (pkgs.rust-bin.nightly.latest.default.override {
      extensions = [ "rust-src" "rust-analyzer" ];
    })

    # 构建缓存
    sccache

    # 常用 cargo 工具（对齐 rust.nu 的 stacks:cargo，nixpkgs 已含）
    bacon
    cargo-bloat
    cargo-edit
    cargo-expand
    cargo-feature
    cargo-pgo
    cargo-rail
    cargo-wasi
    rust-script
    trunk
    # trunk shells out to wasm-bindgen-cli for the JS glue step; without it
    # trunk silently downloads a binary from GitHub into ~/.trunk. Pin the
    # crate side to the same version (skiff workspace: wasm-bindgen =0.2.127).
    wasm-bindgen-cli
    wasm-tools
    #bugstalker
  ];

  # 注：rust.nu 中另有 cargo-tree / cross / cargo-eval / wit-deps-cli / wit-bindgen-cli，
  # nixpkgs 暂未提供，此处省略（需要时可用 cargo install 补装）。

  # No RUSTC_WRAPPER: sccache measured a 9.6% hit rate on Rust and cost ~24s of
  # hashing/write overhead per cold build. What it buys (cheap deletion of target/)
  # is moot: artifacts now live in a shared build-dir and target/ holds only final
  # outputs. See ~/.cargo/config.toml for the build-dir / profile settings.
  environment.variables = {
    CARGO_HOME  = "$HOME/.cargo";
    RUSTUP_HOME = "$HOME/.rustup";
  };

  # —— hub.yaml rust stacks 的 crate 预热 ——
  # user oneshot：登录时（default.target）把 rustStackCrates 全部灌入 cargo registry 缓存，
  # 幂等（已缓存的不会重下）；可随时 `systemctl --user start rust-crate-prewarm` 手动补烧。
  # 走 ~/.cargo/config.toml 的 Clash 代理，未加 crates 镜像。
  systemd.user.services.rust-crate-prewarm = {
    description = "Pre-fetch hub.yaml rust-stack crates into cargo cache";
    path = [ rustToolchain ];
    serviceConfig = {
      Type = "oneshot";
      Nice = 10;
    };
    script = ''
      proj="$HOME/.cargo/crate-prewarm"
      mkdir -p "$proj"
      cat > "$proj/Cargo.toml" <<'EOF'
${prewarmCargoToml}
EOF
      cd "$proj"
      cargo fetch
    '';
    wantedBy = [ "default.target" ];
  };

  # —— 每天 12:00 用 cargo-gc 清理各仓 target/ 的旧版本产物与未被任何 Cargo.lock 引用的 cargo 缓存 ——
  # 工具不在 nix store 里：源码 ~/tools/cargo-gc，cargo install --path . 装到 ~/.cargo/bin/cargo-gc。
  # 有 rust 进程（cargo/rustc/...）在跑时跳过本轮，免得和正在进行的构建抢文件。
  # 手动触发：systemctl --user start cargo-gc（只看不删：直接跑 cargo-gc）。
  systemd.user.services.cargo-gc = {
    description = "Prune stale Rust build artifacts and cargo caches (cargo-gc --apply)";
    path = [ pkgs.procps ];
    serviceConfig = {
      Type = "oneshot";
      Nice = 10;
      TimeoutStartSec = "30m";
    };
    script = ''
      if pgrep -x cargo >/dev/null || pgrep -x rustc >/dev/null || pgrep -x rustdoc >/dev/null || pgrep -x clippy-driver >/dev/null; then
        echo "cargo/rustc running — skipped"
        exit 0
      fi
      exec /home/${user}/.cargo/bin/cargo-gc --apply
    '';
  };

  systemd.user.timers.cargo-gc = {
    description = "Daily cargo-gc at noon";
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnCalendar = "*-*-* 12:00:00";
      Persistent = true;
    };
  };
}
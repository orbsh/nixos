{ pkgs, ... }: {
  environment.systemPackages = with pkgs; [
    gcc
    cmake
    gnumake
    pkg-config
    curl.dev    # libcurl headers (curl/curl.h) for rdkafka-sys etc.
    # CEF's `libcef_dll_wrapper` (skiff): cef-dll-sys drives cmake with the Ninja generator and
    # compiles the wrapper with clang. Neither is optional for that build.
    ninja
    clang
  ];
}

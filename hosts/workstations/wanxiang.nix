{ ... }: {
  rime.pinyin.octagram.enable = true;

  # https://github.com/amzxyz/RIME-LMDG/releases/download/LTS/wanxiang-lts-zh-hans.gram
  rime.pinyin.wanxiang.src = {
    url = "http://box.d/nixos/wanxiang-lts-zh-hans.gram";
    hash = "sha256-j68GaYigD90x4NgPIx4LjbjqePNBKzIUxwD9PrtTrw4=";
  };
}

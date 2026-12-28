# Shared core CLI utilities across all OSs
{ pkgs }: with pkgs; [
  # Network
  curl
  wget

  # File/directory utilities
  bat
  eza
  fd
  fzf
  ripgrep
  tree
  yazi
  jq
  yq

  # Crypto / password store (keys and GitHub sync are managed separately)
  openssl
  gnupg
  pass

  # Shell environment
  go-task
  mise

  # System monitoring
  btop
  fastfetch

  # Screenshot / audio control
  flameshot
  pavucontrol

  # Archiving
  zip
  unzip
  p7zip
  gzip
  bzip2
  xz
  zstd
  gnutar
  pigz
  lz4
  rar
  unar

  # Networking
  net-tools
  # tmate removed: marked insecure in nixpkgs (unmaintained since 2019-11, CVE-2018-19387).

]

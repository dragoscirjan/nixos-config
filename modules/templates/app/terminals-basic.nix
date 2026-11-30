{ pkgs, isHomeManager ? false, ... }:

let
  sharedPackages = with pkgs; [
    ghostty
    tmux
  ] ++ lib.optionals stdenv.hostPlatform.isLinux [
    wl-clipboard
  ];
in
if isHomeManager then {
  home.packages = sharedPackages;
} else {
  environment.systemPackages = sharedPackages;
}

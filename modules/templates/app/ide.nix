# Work/IDE template — editors and IDEs
{ pkgs, isHomeManager ? false, ... }:

let
  sharedPackages = with pkgs; [
    # Text editors
    codeium
    helix
    vscode

    # Extended editors / AI-assisted
    antigravity # Current upstream package from the antigravity-nix flake input
    code-cursor
    kiro

    # JetBrains IDEs
    android-studio
    jetbrains.clion
    jetbrains.goland
    jetbrains.idea
    jetbrains.phpstorm
    jetbrains.pycharm
    jetbrains.rust-rover
    jetbrains.webstorm
  ];
in
{
  imports = [ ./ide-basic.nix ];
} // (if isHomeManager then {
  home.packages = sharedPackages;
} else {
  environment.systemPackages = sharedPackages;

  # Sublime Text via Flatpak (nixpkgs build broken due to EOL openssl)
  modules.flatpak.packages = [
    "com.sublimetext.three"
  ];
})

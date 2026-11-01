{ pkgs, darwinConfigurations }:

let
  packagesFor = host: host.config.home-manager.users.dragosc.home.packages;
  named = name: packages: builtins.filter (p: (p.pname or p.name) == name) packages;
  nixOnly = host:
    let
      packages = packagesFor host;
      casks = map (c: c.name) host.config.homebrew.casks;
    in
    builtins.length (named "ghostty-bin" packages) == 1
    && builtins.length (named "wezterm" packages) == 1
    && named "ghostty" packages == [ ]
    && !(builtins.elem "ghostty" casks)
    && !(builtins.elem "wezterm" casks);

  packages = packagesFor darwinConfigurations.mac-m1;
  ghostty = builtins.head (named "ghostty-bin" packages);
  wezterm = builtins.head (named "wezterm" packages);
in
assert pkgs.lib.assertMsg
  (pkgs.lib.all nixOnly (builtins.attrValues darwinConfigurations))
  "Each macOS host must install exactly one Nix Ghostty and WezTerm package, without Homebrew casks";
pkgs.runCommand "darwin-terminal-bundles" { } ''
  test -f "${ghostty}/Applications/Ghostty.app/Contents/Info.plist"
  test -x "${ghostty}/Applications/Ghostty.app/Contents/MacOS/ghostty"
  test -x "${ghostty}/bin/ghostty"

  app="${wezterm}/Applications/WezTerm.app"
  test -f "$app/Contents/Info.plist"
  for program in wezterm wezterm-mux-server wezterm-gui strip-ansi-escapes; do
    test -x "$app/Contents/MacOS/$program"
    test -L "${wezterm}/bin/$program"
    # Nix fixup normalizes store-local symlinks to relative paths.
    test "$(readlink -f "${wezterm}/bin/$program")" = "$app/Contents/MacOS/$program"
    test ! -e "$app/$program"
  done
  test -f "$app/Contents/Resources/wezterm.sh"

  touch "$out"
''

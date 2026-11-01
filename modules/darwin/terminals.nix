# macOS terminal packages managed by Nix, not Homebrew.
{ pkgs, ... }:

let
  # Backport the upstream Darwin bundle layout/signing fix without changing
  # the nixpkgs pin. Remove this override once the pinned recipe includes it:
  # https://github.com/NixOS/nixpkgs/blob/master/pkgs/by-name/we/wezterm/package.nix
  wezterm = pkgs.wezterm.overrideAttrs (old: {
    nativeBuildInputs = (old.nativeBuildInputs or [ ]) ++ [ pkgs.rcodesign ];

    preFixup = (old.preFixup or "") + ''
      app="$out/Applications/WezTerm.app"
      mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
      for program in wezterm wezterm-mux-server wezterm-gui strip-ansi-escapes; do
        if [ -f "$app/$program" ]; then
          mv "$app/$program" "$app/Contents/MacOS/$program"
        fi
        test -x "$app/Contents/MacOS/$program"
        ln -sfn "$app/Contents/MacOS/$program" "$out/bin/$program"
      done
      if [ -f "$app/wezterm.sh" ]; then
        mv "$app/wezterm.sh" "$app/Contents/Resources/wezterm.sh"
      fi
    '';

    postFixup = (old.postFixup or "") + ''
      rcodesign sign "$out/Applications/WezTerm.app"
    '';
  });
in
{
  home.packages = [ pkgs.ghostty-bin wezterm ];
}

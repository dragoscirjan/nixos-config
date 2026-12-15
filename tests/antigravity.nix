# Check the packages users receive, without building or launching Antigravity.
{ pkgs, expected, packageLists }:

let
  usesCurrentAntigravity = packages:
    let
      installed = builtins.filter
        (package: builtins.elem (package.pname or "") [ "antigravity" "google-antigravity2" ])
        packages;
    in
    builtins.length installed == 1
    && (builtins.head installed).drvPath == expected.drvPath;
in
assert pkgs.lib.assertMsg (builtins.all usesCurrentAntigravity packageLists)
  "Every full-profile host must install exactly the locked antigravity-nix default package";
pkgs.runCommand "antigravity-current" { } ''
  touch "$out"
''

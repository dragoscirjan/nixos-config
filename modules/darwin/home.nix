# Home Manager module for the macOS user (dragosc). Ports the tw-nixos
# reference "full workstation" template set to Darwin wherever the
# packages are actually buildable/functional (verified via `nix eval`,
# not assumed) — GUI apps with no Darwin support, or that fail their own
# outPath eval (e.g. steam), are excluded; the real gap is filled by
# Homebrew casks/brews (modules/darwin/homebrew.nix) instead.
{ config, pkgs, lib, synergyVersion, ... }:

let
  availableHere = lib.filter (lib.meta.availableOn pkgs.stdenv.hostPlatform);

  # `availableHere` only checks meta.platforms (cheap, eval-time) — it does
  # NOT catch packages that evaluate/build a derivation fine but actually
  # crash mid-build on real Darwin hardware. codeium is one such case
  # (proprietary binary crashes during its build/fixup phase on
  # aarch64-darwin, confirmed via a live `darwin-rebuild switch` failure
  # with a SIGSEGV-style register dump) — drop it explicitly by name.
  dropByName = names: lib.filter (p: !(builtins.elem (p.pname or p.name or "") names));

  # nixpkgs podman 6.2.1 pulls in krunkit -> libkrun-efi -> rutabaga_gfx -> gfxstream,
  # which currently fails to compile on aarch64-darwin. We use Apple Virtualization
  # (provider = "applehv" via vfkit + gvproxy), so omit krunkit on Darwin.
  darwinPodman = pkgs.podman.override {
    krunkit = { meta.platforms = [ ]; };
  };

  # gdscript-formatter 0.28.0 builds cleanly on Darwin, but its cli_tests.rs
  # integration test fails in nixpkgs checkPhase with NotFound for the binary.
  darwinGdscriptFormatter = pkgs.gdscript-formatter.overrideAttrs (_: {
    doCheck = false;
  });

  ideBasic = import ../templates/app/ide-basic.nix { inherit pkgs config; isHomeManager = true; };
  aiLlmBasic = import ../templates/app/ai-llm-basic.nix { inherit pkgs lib config; isHomeManager = true; };
  # Install Fish from this package list without enabling Home Manager's Fish
  # module. chezmoi owns config.fish and the other shell startup files.
  shells = import ../templates/app/shells.nix { inherit pkgs lib; isHomeManager = true; };
in
{
  # home.username / home.homeDirectory are intentionally NOT set here.
  # home-manager's nix-darwin integration derives them directly from
  # users.users.dragosc.{name,home} (see modules/darwin/common.nix) at
  # normal priority; setting them again here would conflict.
  home.stateVersion = "24.11"; # Ensure this matches your installation version

  home.sessionPath = [ "$HOME/.local/bin" ];

  # NOTE: modules/common/ai-mcps.nix is intentionally NOT imported here —
  # it relies on pkgs.buildFHSEnv (bubblewrap/Linux namespaces), which has
  # no Darwin equivalent and fails to evaluate on aarch64-darwin.
  #
  # gaming.nix (steam/wine/openttd) and hw/tower.nix + hw/gpu-amd.nix
  # (AMD-tower-hardware-specific) are excluded entirely: steam passes
  # meta.availableOn but fails a deeper outPath-forcing eval on Darwin,
  # wine/openttd are Linux-only, and the hw/* templates don't apply to
  # Apple Silicon at all.
  #
  # Everything else below reuses `availableHere` (lib.filter over
  # lib.meta.availableOn) rather than hand-picked exclusions — this stays
  # correct automatically as the shared template lists evolve, and was
  # verified via direct `nix eval --impure` (system=aarch64-darwin) to
  # safely drop only genuinely-unsupported packages (chromium, ghostty,
  # android-studio, gimp, krita, lunacy, celluloid, vlc, libreoffice,
  # wpsoffice, notion) without crashing on the packages bundled alongside
  # them (firefox, tmux, etc).
  # Packages broken or uncached to build on aarch64-darwin in nixpkgs:
  # - codeium: proprietary binary crashes during build/fixup on Apple Silicon.
  # - blender: jolt-physics-5.6.0 requires macOS 15 Metal headers
  #   (MTLPipelineOptionBindingInfo) against nixpkgs' apple-sdk-14.4.
  #   Installed declaratively via modules/darwin/casks.nix instead.
  # - wezterm: bundled cairo-sys-rs fails to compile under nixpkgs Clang 23
  #   (-Wincompatible-pointer-types). Installed via modules/darwin/casks.nix instead.
  # - godot: uncached C++ source build on Darwin; newer native Godot.app
  #   installed declaratively via modules/darwin/casks.nix instead.
  # - podman: replaced below by darwinPodman (omits broken krunkit/gfxstream dep).
  # - gdscript-formatter: replaced below by darwinGdscriptFormatter (skips broken cli_tests.rs).
  home.packages = dropByName [ "codeium" "blender" "wezterm" "godot" "podman" "gdscript-formatter" ] (
    (import ../common/git.nix { inherit pkgs; })
    ++ (availableHere (import ../common/common.nix { inherit pkgs; }))
    ++ (import ../common/fonts.nix { inherit pkgs; })
    ++ shells.home.packages
    ++ (import ../templates/app/languages-basic.nix { inherit pkgs; isHomeManager = true; }).home.packages
    ++ (import ../templates/app/languages.nix { inherit pkgs; isHomeManager = true; }).home.packages
    ++ (availableHere (import ../templates/app/browsers-basic.nix { inherit pkgs; isHomeManager = true; }).home.packages)
    ++ (import ../templates/app/browsers.nix { inherit pkgs; isHomeManager = true; }).home.packages
    ++ (availableHere (import ../templates/app/terminals-basic.nix { inherit pkgs; isHomeManager = true; }).home.packages)
    ++ (import ../templates/app/terminals.nix { inherit pkgs; isHomeManager = true; }).home.packages
    ++ ideBasic.home.packages
    ++ (availableHere (import ../templates/app/ide.nix { inherit pkgs; isHomeManager = true; }).home.packages)
    ++ (availableHere (import ../templates/app/design.nix { inherit pkgs; isHomeManager = true; }).home.packages)
    ++ (availableHere (import ../templates/app/media.nix { inherit pkgs; isHomeManager = true; }).home.packages)
    ++ (availableHere (import ../templates/app/office.nix { inherit pkgs; isHomeManager = true; }).home.packages)
    ++ aiLlmBasic.home.packages
    ++ (import ../templates/app/ai-llm.nix { inherit pkgs; isHomeManager = true; }).home.packages
    ++ (import ../templates/app/virtualization.nix { inherit pkgs; isHomeManager = true; }).home.packages
  )
  # Darwin-specific package overrides + native Apple Silicon Podman helpers.
  ++ [
    darwinPodman
    darwinGdscriptFormatter
    pkgs.gvproxy
    pkgs.vfkit
  ];

  # Configure Podman on macOS to locate its Nix-provided VM/network helpers
  # and use Apple Virtualization (applehv) + Nix podman-compose by default.
  xdg.configFile."containers/containers.conf".text = ''
    [engine]
    helper_binaries_dir = [
      "${pkgs.gvproxy}/bin",
      "${pkgs.vfkit}/bin",
    ]
    compose_providers = ["${pkgs.podman-compose}/bin/podman-compose"]

    [machine]
    provider = "applehv"
  '';

  # ollama etc. model storage: use the user-writable per-machine path
  # (see modules/templates/app/ai-llm-basic.nix), not the NixOS-service
  # -owned /var/lib path.
  home.sessionVariables = aiLlmBasic.home.sessionVariables;

  fonts.fontconfig.enable = true;

  # Shared SSH bootstrap: generate ~/.ssh/id_ed25519 if missing, on every
  # `darwin-rebuild switch` / `home-manager switch`. Never overwrites.
  home.activation.ensureSshKey = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
    run ${import ../common/ssh.nix { inherit pkgs; }}
  '';

  # Auto-fetch latest Neovim release (darwin-aware tarball name, see
  # modules/templates/app/ide-basic.nix).
  home.activation.installNeovimLatest = ideBasic.home.activation.installNeovimLatest;

  # Pre-create the shared GGUF models folder for llama-cpp/koboldcpp (see
  # modules/templates/app/ai-llm-basic.nix).
  home.activation.ensureLlamaModelsDir = aiLlmBasic.home.activation.ensureLlamaModelsDir;

  # Reinstall the configured Synergy release on every activation.
  home.activation.installSynergy = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
    run /usr/bin/env PATH="/usr/bin:/bin:$PATH" ${pkgs.bash}/bin/bash \
      ${./../../install-synergy.sh} ${lib.escapeShellArg synergyVersion}
  '';

  # chezmoi: init/apply dotfiles on first Home Manager activation (see
  # modules/templates/app/shells.nix; GITHUB_USERNAME defaults to
  # dragoscirjan there).
  home.activation.chezmoiInit = shells.home.activation.chezmoiInit;

  programs.home-manager.enable = true;
}

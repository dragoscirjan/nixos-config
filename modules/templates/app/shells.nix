{ pkgs, lib ? null, isHomeManager ? false, ... }@args:

let
  # NOTE: githubUsername is deliberately NOT a named lambda arg. NixOS's
  # module system satisfies every *named* function arg via
  # `config._module.args.<name>` (falling back to the lambda's own default
  # ONLY if that arg is provided some other way, e.g. `isHomeManager` is
  # explicitly set via flake.nix's `specialArgs`) -- an undeclared name
  # with no matching _module.args entry throws "attribute ... missing"
  # even though it has a `?` default. Reading it off the `...` catch-all
  # via `args.githubUsername or ...` sidesteps that entirely.
  githubUsername = args.githubUsername or "dragoscirjan";

  # IMPORTANT: Nix installs these tools but does not initialize them in any
  # shell. Shell startup, ordering, and guards for autojump, bash-preexec,
  # atuin, and zoxide
  # are owned by the chezmoi source template at
  # ~/.local/share/chezmoi/.chezmoitemplates/dot_xshrc.sh. Do not add
  # programs.* shell-init configuration for them here.
  sharedPackages = with pkgs; [
    # Shell environments & Prompts
    autojump
    bash-preexec
    atuin
    chezmoi
    oh-my-posh
    zoxide

    # Alternate Shells
    fish
    nushell
    powershell
    zsh
    shellcheck
  ];

  dotfilesUrl = "https://github.com/${githubUsername}/dotfiles";

  # Idempotent: only clones if the chezmoi source dir doesn't already exist,
  # then always re-applies (safe/no-op if nothing changed).
  #
  # Activation and the systemd user service have a restricted PATH.
  # chezmoi invokes git, and Git may invoke ssh for private externals.
  chezmoiInitScript = pkgs.writeShellScript "chezmoi-init" ''
    export PATH="${pkgs.git}/bin:${pkgs.openssh}/bin:$PATH"
    if [ ! -d "$HOME/.local/share/chezmoi/.git" ]; then
      ${pkgs.chezmoi}/bin/chezmoi init ${dotfilesUrl}
    fi
    ${pkgs.chezmoi}/bin/chezmoi apply --no-tty
  '';
in
if isHomeManager then {
  home.packages = sharedPackages;

  # chezmoi: init dotfiles on first Home Manager activation (standalone
  # Linux + Darwin/macOS -- NixOS hosts use the systemd user service below
  # instead, since they don't run Home Manager).
  home.activation.chezmoiInit = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
    run ${chezmoiInitScript}
  '';
} else {
  environment.systemPackages = sharedPackages;

  # Clear oh-my-posh cache on rebuild to avoid broken Nix store paths
  system.activationScripts.clearOhMyPoshCache = ''
    rm -rf /home/dragosc/.cache/oh-my-posh
  '';

  # ── chezmoi: init dotfiles on first activation ────────────────────────────
  systemd.user.services."chezmoi-init" = {
    description = "Initialise chezmoi dotfiles";
    wantedBy = [ "default.target" ];
    after = [ "network-online.target" ];

    # Ensure this service ONLY runs for the dragosc user session
    unitConfig = {
      ConditionUser = "dragosc";
    };

    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
      ExecStart = chezmoiInitScript;
    };
  };
}

{ pkgs, lib, synergyVersion, ... }:

{
  imports = [
    ./remote-control-basic.nix
  ];

  environment.systemPackages = with pkgs; [
    lan-mouse
    teamviewer
  ];

  # Use the shared installer on boot and on every system switch.
  #
  # KNOWN BUG (see synergy-issue.txt): the Flatpak build's synergy-security
  # binary only recognizes ID=Ubuntu in /etc/os-release, but inside any
  # Flatpak sandbox /etc/os-release reports the Flatpak runtime ID instead
  # -- so TLS cert generation silently fails regardless of host distro.
  # Workaround: generate a cert manually via openssl and launch
  # synergy-core directly with --enable-crypto --tls-cert <path>.
  systemd.services.synergy-install = {
    description = "Install the configured Synergy Flatpak version";
    wantedBy = [ "multi-user.target" "sysinit-reactivation.target" ];
    partOf = [ "sysinit-reactivation.target" ];
    after = [ "network-online.target" "flatpak-install.service" ];
    wants = [ "network-online.target" "flatpak-install.service" ];
    path = [ pkgs.coreutils pkgs.curl pkgs.flatpak pkgs.ostree ];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
      ExecStart = pkgs.writeShellScript "synergy-install" ''
        exec ${pkgs.bash}/bin/bash ${../../install-synergy.sh} ${lib.escapeShellArg synergyVersion} --flatpak
      '';
    };
  };
}

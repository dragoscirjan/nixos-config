{ pkgs, synergyVersion, ... }:

let
  synergyFileName = "synergy-${synergyVersion}-linux-noble-x86_64.flatpak";
  synergyDownloadPage = "https://symless.com/synergy/download/package/synergy-personal-v3/flatpak/${synergyFileName}";
in
{
  imports = [
    ./remote-control-basic.nix
  ];

  environment.systemPackages = with pkgs; [
    lan-mouse
    teamviewer
  ];

  # Resolve the vendor's current guest token at activation, not in the store.
  # The version comes from flake.nix; failures leave the installed app intact.
  #
  # KNOWN BUG (see synergy-issue.txt): the Flatpak build's synergy-security
  # binary only recognizes ID=Ubuntu in /etc/os-release, but inside any
  # Flatpak sandbox /etc/os-release reports the Flatpak runtime ID instead
  # -- so TLS cert generation silently fails regardless of host distro.
  # Workaround: generate a cert manually via openssl and launch
  # synergy-core directly with --enable-crypto --tls-cert <path>.
  systemd.services.synergy-install = {
    description = "Install the configured Synergy Flatpak version";
    wantedBy = [ "multi-user.target" ];
    after = [ "network-online.target" "flatpak-install.service" ];
    wants = [ "network-online.target" "flatpak-install.service" ];
    path = [ pkgs.coreutils ];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
      ExecStart = pkgs.writeShellScript "synergy-install" ''
        set -euo pipefail
        bundle=$(mktemp --suffix=.flatpak)
        trap 'rm -f "$bundle"' EXIT
        page=$(${pkgs.curl}/bin/curl --fail --silent --show-error --location \
          --proto '=https' --proto-redir '=https' \
          --connect-timeout 30 --max-time 60 "${synergyDownloadPage}")
        if [[ ! "$page" =~ (eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+) ]]; then
          echo "Synergy download page did not provide a guest token." >&2
          exit 1
        fi
        # Pass the signed URL on stdin so the token is not exposed in argv.
        printf 'url = "https://symless.com/synergy/api/download/${synergyFileName}?token=%s"\n' \
          "''${BASH_REMATCH[1]}" | \
          ${pkgs.curl}/bin/curl --config - --fail --silent --show-error --location \
            --proto '=https' --proto-redir '=https' \
            --connect-timeout 30 --max-time 900 --output "$bundle"
        if [[ "$(head -c 7 "$bundle")" != flatpak ]]; then
          echo "Synergy download is not a Flatpak bundle." >&2
          exit 1
        fi
        ${pkgs.flatpak}/bin/flatpak install --system --noninteractive --or-update "$bundle"
      '';
    };
  };
}

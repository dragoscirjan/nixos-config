# Virtualization template — Docker, Podman, libvirt/QEMU
{ pkgs, isHomeManager ? false, ... }:

let
  sharedPackages = with pkgs; [
    docker
    docker-buildx
    docker-compose
    podman
    podman-compose
    podman-tui
    qemu
    skopeo
    virt-manager
  ];
in
if isHomeManager then {
  home.packages = sharedPackages;
} else {
  environment.systemPackages = sharedPackages;

  # ── Docker ────────────────────────────────────────────────────────────────
  virtualisation.docker = {
    enable = true;
    enableOnBoot = true;
  };

  # ── Podman (no dockerCompat — Docker is present) ───────────────────────────
  virtualisation.podman = {
    enable = true;
    dockerCompat = false;
    dockerSocket.enable = false;
    defaultNetwork.settings.dns_enabled = true;
  };

  # ── libvirt / QEMU ────────────────────────────────────────────────────────
  virtualisation.libvirtd.enable = true;

  # During live activation, libvirt can start machined before NixOS restores
  # its socket. Request both in one transaction so the socket starts first.
  systemd.services.systemd-machined.wants = [ "systemd-machined.socket" ];

  # ── User groups ───────────────────────────────────────────────────────────
  users.users.dragosc.extraGroups = [ "docker" "libvirtd" ];
}

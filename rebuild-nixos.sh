#!/usr/bin/env bash

set -euo pipefail

ACTION=${1:-switch}
HOST=$(hostname)
# Truncate .lan domain from hostname if present (common on macOS)
HOST=${HOST%.lan}
UPDATE_LOCK=${2:-}

# Detect OS
OS="$(uname -s)"

if [[ "$ACTION" == "build" ]]; then
  if [[ "$OS" != "Linux" || ! -f /etc/NIXOS ]]; then
    echo "Error: The build-only action requires NixOS." >&2
    exit 1
  fi
elif [[ "$ACTION" != "switch" && "$ACTION" != "test" ]]; then
  echo "Error: Invalid action '$ACTION'. Use 'build', 'switch' or 'test'." >&2
  exit 1
fi

if [[ -n "$UPDATE_LOCK" && "$UPDATE_LOCK" != "--update" ]]; then
  echo "Error: Invalid option '$UPDATE_LOCK'. Supported: --update" >&2
  exit 1
fi

if [[ "$UPDATE_LOCK" == "--update" ]]; then
  echo "Updating flake.lock before rebuild..."
  nix flake update
fi

echo "Detected OS: $OS"
echo "Target Host: $HOST"

if [[ "$ACTION" == "build" ]]; then
  echo "Building the NixOS system without activation..."
  exec nix build ".#nixosConfigurations.$HOST.config.system.build.toplevel" \
    --print-out-paths --no-link --option max-jobs 1 --no-write-lock-file
fi

COMMON_FLAGS=(--flake ".#$HOST" --option max-jobs 1 --no-write-lock-file)

if [[ "$OS" == "Linux" ]]; then
  if [ -f /etc/NIXOS ]; then
    if (( EUID == 0 )) && [[ -n "${SUDO_USER:-}" ]]; then
      echo "Error: Run this script as your normal user, without sudo." >&2
      echo "nixos-rebuild will elevate only the activation step." >&2
      exit 1
    fi

    echo "Running nixos-rebuild for NixOS..."
    NIXOS_FLAGS=("${COMMON_FLAGS[@]}")
    if [[ "$HOST" == "tw-nixos" ]]; then
      NIXOS_FLAGS+=(--install-bootloader)
    fi
    nixos-rebuild "$ACTION" "${NIXOS_FLAGS[@]}" --sudo
  else
    echo "Running home-manager for standalone Linux..."
    # home-manager doesn't use sudo to switch user profiles
    # Default to current user @ hostname
    home-manager "$ACTION" --flake ".#$USER@$HOST" --option max-jobs 1 --no-write-lock-file
  fi
elif [[ "$OS" == "Darwin" ]]; then
  echo "Running darwin-rebuild for macOS..."
  darwin-rebuild "$ACTION" "${COMMON_FLAGS[@]}"
else
  echo "Error: Unsupported OS '$OS'" >&2
  exit 1
fi

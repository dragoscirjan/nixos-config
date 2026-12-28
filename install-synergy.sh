#!/usr/bin/env bash
# Install the requested Symless release. macOS uses the Apple Silicon DMG;
# Linux uses the x86_64 DEB, RPM, or Flatpak published by Symless.
# Usage: ./install-synergy.sh VERSION [--flatpak]
set -euo pipefail

info() { printf '%s\n' "$1"; }
error() { printf '%s\n' "$1" >&2; exit 1; }

if [[ $# -lt 1 || -z "$1" ]]; then
    error "Usage: $0 VERSION [--flatpak]"
fi
version=$1
format=${2:-}

vendor=https://symless.com/synergy
work_dir=$(mktemp -d)
mount_point=''
stage=''
cleanup() {
    if [[ -n "$stage" ]]; then
        if [[ -e "$stage/previous.app" || -L "$stage/previous.app" ]]; then
            printf 'The previous Synergy app is saved at %s/previous.app.\n' "$stage" >&2
        else
            rm -rf "$stage"
        fi
    fi
    if [[ -n "$mount_point" ]] && ! hdiutil detach "$mount_point" -quiet; then
        printf 'Could not detach the Synergy disk image at %s.\n' "$mount_point" >&2
        return
    fi
    rm -rf "$work_dir"
}
trap cleanup EXIT

fetch_package() {
    local platform=$1 filename=$2 dest=$3 page token_pattern
    local -a options=(--globoff --fail --silent --show-error --location
        --proto '=https' --proto-redir '=https' --connect-timeout 30)
    info "Downloading $filename for $platform..."
    if ! page=$(curl --disable "${options[@]}" --max-time 60 \
        "$vendor/download/package/synergy-personal-v3/$platform/$filename"); then
        error "Could not load the Synergy download page for $platform."
    fi
    # The vendor embeds the guest token as JSON, sometimes escaped in HTML.
    token_pattern='\\?"token\\?"[[:space:]]*:[[:space:]]*\\?"(eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)\\?"'
    if [[ ! "$page" =~ $token_pattern ]]; then
        error "The Synergy download page did not provide a guest token."
    fi
    # curl reads the token from stdin, keeping it out of logs and argv.
    if ! printf '%s' "${BASH_REMATCH[1]}" | curl --disable "${options[@]}" \
        --max-time 900 --get --data-urlencode token@- --output "$dest" \
        "$vendor/api/download/$filename"; then
        error "Could not download $filename."
    fi
}

install_macos() {
    local dmg="$work_dir/synergy.dmg" mount_dir="$work_dir/mnt" target=/Applications/Synergy.app
    fetch_package macos "synergy-$version-macos-arm64.dmg" "$dmg"
    mkdir -p "$mount_dir"
    hdiutil attach "$dmg" -mountpoint "$mount_dir" -nobrowse -readonly -quiet
    mount_point=$mount_dir

    # Stage on the destination volume before modifying the installed bundle.
    stage=$(mktemp -d /Applications/.synergy.XXXXXX)
    info "Copying Synergy.app to /Applications..."
    if ! cp -R "$mount_dir/Synergy.app" "$stage/Synergy.app"; then
        error "Could not copy the new Synergy app."
    fi
    if [[ -e "$target" || -L "$target" ]]; then
        mv "$target" "$stage/previous.app"
    fi
    if ! mv "$stage/Synergy.app" "$target"; then
        if [[ ! -e "$target" && ! -L "$target" && ( -e "$stage/previous.app" || -L "$stage/previous.app" ) ]]; then
            mv "$stage/previous.app" "$target" || true
        fi
        error "Could not replace the Synergy app."
    fi
    rm -rf "$stage"
    stage=''
}

as_root() {
    if (( EUID == 0 )); then
        "$@"
    else
        sudo "$@"
    fi
}

install_flatpak() {
    local bundle=$1 repo="$work_dir/repo" ref=app/com.symless.synergy/x86_64/master
    local expected installed

    # Synergy bundles do not reliably expose a version. Compare the exact
    # commits before asking Flatpak to modify the system installation.
    ostree --repo="$repo" init --mode=archive
    flatpak build-import-bundle --no-update-summary "$repo" "$bundle"
    expected=$(ostree --repo="$repo" rev-parse "$ref")
    [[ "$expected" =~ ^[0-9a-f]{64}$ ]] || error "Invalid Synergy bundle commit."

    if installed=$(flatpak info --system --show-commit "$ref" 2>/dev/null) &&
        [[ "$installed" == "$expected" ]]; then
        info "The requested Synergy Flatpak is already installed."
        return
    fi

    # A bundle install updates an existing ref. Do not uninstall it first.
    as_root flatpak install --system --noninteractive --bundle "$bundle"
    installed=$(flatpak info --system --show-commit "$ref")
    [[ "$installed" == "$expected" ]] || error "Synergy Flatpak commit verification failed."
}

install_linux() {
    local platform=$1 build=$2 suffix=$3 dest="$work_dir/synergy.$3"
    fetch_package "$platform" "synergy-$version-linux-$build-x86_64.$suffix" "$dest"
    case "$suffix" in
        deb) as_root apt-get install -y --reinstall --allow-downgrades "$dest" ;;
        rpm) as_root rpm -U --replacepkgs --oldpackage "$dest" ;;
        flatpak) install_flatpak "$dest" ;;
    esac
}

case "$(uname -s):$(uname -m)" in
    Darwin:arm64) install_macos ;;
    Linux:x86_64)
        if [[ "$format" == --flatpak ]]; then
            install_linux flatpak noble flatpak
        else
            # shellcheck disable=SC1091
            . /etc/os-release
            case "${ID:-}:${VERSION_ID:-}" in
                ubuntu:26.04|ubuntu:24.04) install_linux "ubuntu-$VERSION_ID" noble deb ;;
                ubuntu:22.04) install_linux ubuntu-22.04 jammy deb ;;
                debian:13) install_linux debian-13 noble deb ;;
                debian:12) install_linux debian-12 jammy deb ;;
                fedora:42|fedora:43|fedora:44) install_linux "fedora-$VERSION_ID" noble rpm ;;
                arch:*|nixos:*) install_linux flatpak noble flatpak ;;
                *) error "No native Synergy installer for ${ID:-unknown} ${VERSION_ID:-}. Use --flatpak if Flatpak is available." ;;
            esac
        fi
        ;;
    *) error "Synergy requires Apple Silicon macOS or x86_64 Linux." ;;
esac
info "Synergy $version installed."

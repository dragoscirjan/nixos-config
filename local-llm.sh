#!/usr/bin/env bash
set -euo pipefail

# Resolve the physical repository directory even when invoked via a symlink
# (for example, ~/.local/bin/local-llm -> ~/.config/nixos/local-llm.sh).
source_path="${BASH_SOURCE[0]}"
while [[ -L "$source_path" ]]; do
  link_dir="$(cd -- "$(dirname -- "$source_path")" >/dev/null 2>&1 && pwd -P)"
  link_target="$(readlink -- "$source_path")"
  if [[ "$link_target" == /* ]]; then
    source_path="$link_target"
  else
    source_path="$link_dir/$link_target"
  fi
done
script_dir="$(cd -- "$(dirname -- "$source_path")" >/dev/null 2>&1 && pwd -P)"
cli_script="$script_dir/local-llm/cli.py"

if [[ ! -f "$cli_script" ]]; then
  printf 'local-llm.sh: CLI script not found at %s\n' "$cli_script" >&2
  exit 1
fi

ensure_podman_machine() {
  local platform="${LOCAL_LLM_PLATFORM:-$(uname -s)}"
  if [[ "$platform" != "Darwin" || "${LOCAL_LLM_SKIP_PODMAN_INIT:-0}" == "1" ]]; then
    return 0
  fi
  if ! command -v podman >/dev/null 2>&1; then
    return 0
  fi
  if podman info >/dev/null 2>&1; then
    return 0
  fi
  local machines=""
  machines="$(podman machine list --format '{{.Name}}' 2>/dev/null || true)"
  if [[ -z "${machines//[[:space:]]/}" ]]; then
    printf 'local-llm.sh: initializing Podman machine (first-time macOS setup)...\n' >&2
    podman machine init >&2
    printf 'local-llm.sh: starting Podman machine...\n' >&2
    podman machine start >&2
    return 0
  fi

  local target_machine=""
  local first_machine=""
  local line=""
  local clean=""
  while IFS= read -r line; do
    clean="${line//[[:space:]]/}"
    [[ -n "$clean" ]] || continue
    if [[ "$clean" == *'*' ]]; then
      target_machine="${clean%\*}"
      break
    fi
    if [[ "$clean" == "podman-machine-default" ]]; then
      target_machine="$clean"
    fi
    if [[ -z "$first_machine" ]]; then
      first_machine="$clean"
    fi
  done <<< "$machines"
  if [[ -z "$target_machine" ]]; then
    target_machine="$first_machine"
  fi
  printf 'local-llm.sh: starting Podman machine (%s)...\n' "$target_machine" >&2
  podman machine start "$target_machine" >&2
}

if [[ "${1:-}" == "start" ]]; then
  with_librechat=0
  show_help=0
  for arg in "$@"; do
    case "$arg" in
      --with-librechat) with_librechat=1 ;;
      -h|--help) show_help=1 ;;
    esac
  done
  if (( with_librechat == 1 && show_help == 0 )); then
    ensure_podman_machine
  fi
fi

python_bin="${LOCAL_LLM_PYTHON:-}"
if [[ -z "$python_bin" ]]; then
  if command -v python3.13 >/dev/null 2>&1; then
    python_bin="$(command -v python3.13)"
  elif command -v python3 >/dev/null 2>&1; then
    python_bin="$(command -v python3)"
  else
    printf 'local-llm.sh: Python 3.13 is required on PATH (or set LOCAL_LLM_PYTHON).\n' >&2
    exit 1
  fi
fi

exec "$python_bin" -B "$cli_script" "$@"

#!/usr/bin/env bash
# Run the real-host checks as the tenant user (never as root).
# Usage: ./verify_host.sh [tenant-user]
set -euo pipefail
TENANT="${1:-$USER}"
cd "$(dirname "$0")/../.."
if [[ ${EUID} -eq 0 ]]; then
  echo "run as the tenant user, not root" >&2
  exit 1
fi
command -v podman >/dev/null || { echo "podman missing: run setup_rootless_podman_ubuntu.sh first" >&2; exit 1; }
sudo -u "${TENANT}" env "HOME=$(getent passwd "${TENANT}" | cut -d: -f6)" \
  python3 docker_management/real_host_checks.py

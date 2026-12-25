#!/usr/bin/env bash
# Prepare a dedicated Ubuntu Linux host for rootless Podman (run as root).
#
# What it does:
#   1. verifies cgroups v2 and a supported kernel
#   2. installs podman, crun, pasta (passt), uidmap and the registry tooling
#   3. creates one unprivileged tenant user per argument, with its own home
#   4. gives each tenant its own subordinate UID/GID range in /etc/subuid,
#      /etc/subgid (never a shared rootless account)
#   5. enables systemd lingering so containers can restart after a reboot
#   6. prints the verification commands (podman info)
#
# Usage: sudo ./setup_rootless_podman_ubuntu.sh tenant000 tenant001
set -euo pipefail

if [[ ${EUID} -ne 0 ]]; then
  echo "run as root (sudo) - this script only provisions the host" >&2
  exit 1
fi

TENANTS=("$@")
if [[ ${#TENANTS[@]} -eq 0 ]]; then
  echo "usage: $0 <tenant-user> [<tenant-user> ...]" >&2
  exit 1
fi

echo "== checking cgroups v2 =="
if ! stat -fc %T /sys/fs/cgroup | grep -q cgroup2fs; then
  echo "cgroups v2 is not the unified hierarchy; enable it before continuing" >&2
  exit 1
fi

echo "== installing packages =="
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y podman crun passt uidmap slirp4netns fuse-overlayfs \
  dbus-user-session systemd-container ca-certificates curl jq

echo "== creating tenant identities =="
index=0
for tenant in "${TENANTS[@]}"; do
  if ! id "${tenant}" >/dev/null 2>&1; then
    useradd --create-home --shell /bin/bash "${tenant}"
  fi
  sub_start=$((200000 + index * 65536))
  grep -q "^${tenant}:" /etc/subuid || echo "${tenant}:${sub_start}:65536" >> /etc/subuid
  grep -q "^${tenant}:" /etc/subgid || echo "${tenant}:${sub_start}:65536" >> /etc/subgid
  loginctl enable-linger "${tenant}"
  echo "  ${tenant}: subuid/subgid ${sub_start}+65536, lingering enabled"
  index=$((index + 1))
done

echo "== verification =="
for tenant in "${TENANTS[@]}"; do
  echo "-- ${tenant}"
  sudo -iu "${tenant}" podman info --format '{{.Host.Security.Rootless}} {{.Host.CgroupVersion}} {{.Host.OCIRuntime.Name}}'
  sudo -iu "${tenant}" podman unshare cat /proc/self/uid_map
done

echo
echo "next: as each tenant user, run"
echo "  python3 docker_management/real_host_checks.py"

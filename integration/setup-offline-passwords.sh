#!/usr/bin/env bash
set -euo pipefail
# One-time host administration, separate from the API and unprivileged worker.
if ! command -v guestfish >/dev/null || ! command -v libguestfs-make-fixed-appliance >/dev/null; then
  sudo apt-get update
  sudo apt-get install -y libguestfs-tools
fi
if ! test -r /opt/chmod777-guestfs/kernel || ! test -r /opt/chmod777-guestfs/README.fixed; then
  sudo install -d -m 0755 /opt/chmod777-guestfs
  sudo libguestfs-make-fixed-appliance /opt/chmod777-guestfs
  sudo chmod 0644 /opt/chmod777-guestfs/{kernel,initrd,root,README.fixed}
fi
# Rootless appliance smoke test, no guest or host data attached.
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
qemu-img create -q -f qcow2 "$tmp/smoke.qcow2" 16M
LIBGUESTFS_BACKEND=direct LIBGUESTFS_PATH=/opt/chmod777-guestfs guestfish --ro --format=qcow2 -a "$tmp/smoke.qcow2" run
echo "Rootless offline guest provisioning ready."

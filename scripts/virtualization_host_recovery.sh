#!/usr/bin/env bash

set -uo pipefail

URI="qemu:///system"
WORKER="chmod777-vm"
STORAGE="/var/lib/libvirt/images/chmod777"

FAILED=0

section() {
    echo
    echo "======================================"
    echo "$1"
    echo "======================================"
}

section "HOST RECOVERY CHECK"

date -u
hostname
uptime

section "KVM DEVICE"

if [[ -c /dev/kvm ]]; then
    ls -l /dev/kvm
else
    echo "ERROR: KVM unavailable."
    FAILED=1
fi

section "LIBVIRT SERVICE"

if systemctl is-active --quiet libvirtd; then
    echo "Libvirt service is active."
else
    echo "ERROR: Libvirt service is inactive."
    FAILED=1
fi

section "APPARMOR"

if aa-enabled --quiet; then
    echo "AppArmor is enabled."
else
    echo "ERROR: AppArmor is unavailable."
    FAILED=1
fi

section "WORKER ACCOUNT"

if id "$WORKER"; then
    echo "Worker account exists."
else
    FAILED=1
fi

section "HOST RESOURCES"

free -h

if [[ -d "$STORAGE" ]]; then
    df -h "$STORAGE"
else
    echo "ERROR: Storage directory missing."
    FAILED=1
fi

section "LIBVIRT INVENTORY"

if ! virsh -c "$URI" list --all; then
    FAILED=1
fi

section "LIBVIRT NETWORKS"

virsh -c "$URI" net-list --all || FAILED=1

section "VIRTUAL MACHINE DISK INVENTORY"

if [[ -d "$STORAGE/instances" ]]; then
    find "$STORAGE/instances" \
        -type f \
        -name '*.qcow2' \
        -printf '%p | %s bytes\n'
fi

section "TEMPLATE INVENTORY"

if [[ -d "$STORAGE/templates" ]]; then
    find "$STORAGE/templates" \
        -maxdepth 1 \
        -type f \
        -printf '%f | %s bytes\n'
fi

section "RECENT LIBVIRT LOGS"

journalctl \
    -u libvirtd \
    --since "30 minutes ago" \
    --no-pager \
    -n 50

section "RECOVERY RESULT"

if [[ "$FAILED" -eq 0 ]]; then
    echo "Host checks passed."
else
    echo "Host checks detected problems."
fi

echo "No virtual machines or disks were deleted."
echo "No services were restarted automatically."
echo "Application-level reconciliation is still required."

exit "$FAILED"
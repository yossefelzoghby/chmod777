#!/usr/bin/env bash

set -euo pipefail

if [[ "$EUID" -ne 0 ]]; then
    echo "Root privileges required."
    exit 1
fi

source /etc/os-release

case "$ID" in
    arch|linuxmint)
        echo "Supported guest OS: $ID"
        ;;
    *)
        echo "Unsupported guest operating system."
        exit 1
        ;;
esac

if [[ "${1:-}" != "--confirm-guest-template" ]]; then
    echo "Guest template confirmation required."
    exit 1
fi

if [[ "$(systemd-detect-virt)" != "kvm" ]] &&
   [[ "$(systemd-detect-virt)" != "qemu" ]]; then
    echo "This script must run inside a QEMU/KVM guest."
    exit 1
fi

echo "===== CLEANING TEMPLATE IDENTITY ====="

rm -f /etc/ssh/ssh_host_*
rm -f /var/lib/chmod777/firstboot-completed

truncate -s 0 /etc/machine-id

rm -f /var/lib/dbus/machine-id

ln -s /etc/machine-id /var/lib/dbus/machine-id

rm -f /var/lib/systemd/random-seed

echo "===== CLEANING TEMPORARY DATA ====="

rm -f /root/.bash_history

echo "===== TEMPLATE GENERALIZATION COMPLETED ====="

echo "Shut down the guest immediately."
echo "Do not reboot the master template."

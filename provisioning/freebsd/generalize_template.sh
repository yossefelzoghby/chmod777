#!/bin/sh

set -eu

if [ "$(id -u)" -ne 0 ]; then
    echo "Root privileges required."
    exit 1
fi

if [ "$(uname -s)" != "FreeBSD" ]; then
    echo "FreeBSD guest required."
    exit 1
fi

if [ "${1:-}" != "--confirm-guest-template" ]; then
    echo "Guest template confirmation required."
    exit 1
fi

if [ "$(sysctl -n kern.vm_guest)" != "kvm" ]; then
    echo "KVM guest required."
    exit 1
fi

echo "===== DISABLING SSH ====="

sysrc sshd_enable=NO

service sshd onestop || true

echo "===== CLEANING TEMPLATE IDENTITY ====="

rm -f /etc/ssh/ssh_host_*
rm -f /etc/hostid
rm -f /var/db/hostid
rm -f /var/db/chmod777/firstboot-completed

echo "===== CLEANING NETWORK STATE ====="

rm -f /var/db/dhclient.leases.*

echo "===== CLEANING TEMPORARY DATA ====="

rm -f /root/.history
rm -f /root/.sh_history
rm -f /root/.bash_history

sysrc chmod777_firstboot_enable=YES

echo "===== FREEBSD GENERALIZATION COMPLETED ====="
echo "Shut down the master guest immediately."
echo "Do not reboot the master template."

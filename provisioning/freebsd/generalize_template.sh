#!/bin/sh

set -eu
umask 077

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

if [ "$(hostname)" != "freebsd-master" ]; then
    echo "Unexpected master hostname."
    exit 1
fi

test ! -e /var/db/chmod777/firstboot-completed
test ! -e /var/db/chmod777/firstboot-prepared

echo "===== DISABLING SSH ====="

sysrc sshd_enable=NO

echo "===== REMOVING TEMPORARY ADMINISTRATION ====="

rm -rf /root/.ssh

pw usermod -n root -h -

awk -F: '$1 == "root" && $2 == "*" { found=1 }
END { exit !found }' /etc/master.passwd

echo "PASS: Root password authentication disabled"

echo "===== CLEANING TEMPLATE IDENTITY ====="

rm -f /etc/ssh/ssh_host_*
rm -f /etc/hostid
rm -f /var/db/hostid
rm -f /var/db/chmod777/firstboot-completed
rm -f /var/db/chmod777/firstboot-prepared

echo "===== CLEANING MASTER ENTROPY ====="

sysrc entropy_boot_file=NO
sysrc entropy_file=NO
sysrc entropy_dir=NO

rm -f /boot/entropy
rm -f /entropy
rm -f /var/db/entropy-file
rm -f /var/db/entropy/*

test ! -e /boot/entropy
test ! -e /entropy

echo "PASS: Master entropy cache removed"

echo "===== CLEANING NETWORK STATE ====="

rm -f /var/db/dhclient.leases.*

echo "===== CLEANING TEMPORARY DATA ====="

rm -f /root/.history
rm -f /root/.sh_history
rm -f /root/.bash_history

sysrc chmod777_firstboot_enable=YES

echo "===== STOPPING TEMPORARY SSH ====="

if service sshd onestatus >/dev/null 2>&1; then
    service sshd onestop
fi

if service sshd onestatus >/dev/null 2>&1; then
    echo "SSH is still running."
    exit 1
fi

test ! -e /root/.ssh

sync

echo "===== FREEBSD GENERALIZATION COMPLETED ====="
echo "Shut down the master guest immediately."
echo "Do not reboot the master template."

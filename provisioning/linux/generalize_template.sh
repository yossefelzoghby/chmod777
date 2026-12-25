#!/usr/bin/env bash

set -euo pipefail
umask 077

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

VIRT="$(systemd-detect-virt || true)"

if [[ "$VIRT" != "kvm" && "$VIRT" != "qemu" ]]; then
    echo "This script must run inside a QEMU/KVM guest."
    exit 1
fi

if [[ -e /var/lib/chmod777/firstboot-completed ]]; then
    echo "Refusing to generalize a provisioned instance."
    exit 1
fi

systemctl is-enabled --quiet chmod777-firstboot.service

if [[ "$ID" == "linuxmint" || "$ID" == "arch" ]]; then

    case "$ID" in
        linuxmint) MASTER_HOSTNAME="mint-master" ;;
        arch) MASTER_HOSTNAME="arch-master" ;;
    esac

    if [[ "$(hostname)" != "$MASTER_HOSTNAME" ]]; then
        echo "Unexpected master hostname."
        exit 1
    fi

    echo "===== REMOVING TEMPORARY ADMINISTRATOR ====="

    if id templateadmin >/dev/null 2>&1; then

        ADMIN_UID="$(id -u templateadmin)"

        passwd -l templateadmin

        if [[ "$ID" == "linuxmint" ]]; then
            systemctl stop lightdm.service
            systemctl stop ssh.socket
            systemctl stop ssh.service
        else
            systemctl stop sshd.service
        fi

        loginctl terminate-user templateadmin || true

        for attempt in {1..15}; do
            if ! pgrep -u "$ADMIN_UID" >/dev/null; then
                break
            fi
            sleep 1
        done

        if pgrep -u "$ADMIN_UID" >/dev/null; then
            echo "FAIL: Administrator processes remain."
            exit 1
        fi

        userdel -r templateadmin

        rm -f \
            /var/lib/AccountsService/users/templateadmin \
            /var/lib/AccountsService/icons/templateadmin

    fi

    if getent passwd templateadmin >/dev/null; then
        echo "FAIL: Temporary administrator still exists."
        exit 1
    fi

    test ! -e /home/templateadmin

    rm -f /etc/sudoers.d/90-chmod777-templateadmin

    test ! -e /etc/sudoers.d/90-chmod777-templateadmin

    echo "PASS: Temporary administrator removed"

    echo "===== CHECKING REMAINING LOCAL ACCOUNTS ====="

    if getent passwd | awk -F: \
        '$3 >= 1000 && $3 < 65534 {found=1} END {exit !found}'; then

        echo "FAIL: Unexpected local user accounts remain."
        exit 1
    fi

    echo "PASS: No regular local user accounts remain"

    echo "===== CLEANING TEMPORARY INSTALLATION FILES ====="

    find /tmp -maxdepth 1 -type d \
        -name 'chmod777-firstboot.*' \
        -exec rm -rf -- {} +

fi

echo "===== CLEANING TEMPLATE IDENTITY ====="

rm -f /etc/ssh/ssh_host_*
rm -f /var/lib/chmod777/firstboot-completed
rm -f /var/lib/systemd/random-seed

truncate -s 0 /etc/machine-id

rm -f /var/lib/dbus/machine-id
ln -s /etc/machine-id /var/lib/dbus/machine-id

if [[ "$ID" == "arch" ]]; then
    rm -f /boot/loader/random-seed

    test ! -e /boot/loader/random-seed
    test ! -e /root/.ssh/authorized_keys

    test -d /etc/pacman.d/gnupg
    test ! -L /etc/pacman.d/gnupg

    gpgconf --homedir /etc/pacman.d/gnupg --kill all || true

    rm -rf -- /etc/pacman.d/gnupg

    test ! -e /etc/pacman.d/gnupg

    echo "PASS: Arch package keyring removed"
    echo "PASS: Arch boot identity cleaned"
fi

echo "===== CLEANING TEMPORARY DATA ====="

rm -f /root/.bash_history

echo "===== FINAL SECURITY CHECKS ====="

test ! -s /etc/machine-id
test ! -e /var/lib/chmod777/firstboot-completed

if compgen -G '/etc/ssh/ssh_host_*' >/dev/null; then
    echo "FAIL: SSH host keys remain."
    exit 1
fi

echo "PASS: Machine identity cleared"
echo "PASS: SSH host keys removed"
echo "PASS: Firstboot completion marker absent"

sync

echo "===== TEMPLATE GENERALIZATION COMPLETED ====="

echo "Shutting down generalized master."
systemctl poweroff

echo "Do not reboot the master template."

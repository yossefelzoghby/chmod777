
#!/usr/bin/env bash

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [[ "$EUID" -ne 0 ]]; then
    echo "Root privileges required."
    exit 1
fi

source /etc/os-release

case "$ID" in
    arch)
        SSH_SERVICE="sshd.service"
        ;;
    linuxmint)
        SSH_SERVICE="ssh.service"
        ;;
    *)
        echo "Unsupported guest operating system."
        exit 1
        ;;
esac

VIRT="$(systemd-detect-virt || true)"

if [[ "$VIRT" != "kvm" && "$VIRT" != "qemu" ]]; then
    echo "Installation must run inside a QEMU/KVM guest."
    exit 1
fi

for command in \
    python3 ssh-keygen systemctl useradd \
    chpasswd mount umount timeout; do

    if ! command -v "$command" >/dev/null 2>&1; then
        echo "Missing dependency: $command"
        exit 1
    fi
done

if [[ ! -x /usr/sbin/sshd ]]; then
    echo "OpenSSH server is not installed."
    exit 1
fi

echo "===== INSTALLING FIRSTBOOT FILES ====="

install -d -m 755 /opt/chmod777

install -m 644 \
    "$SCRIPT_DIR/guest_firstboot.py" \
    /opt/chmod777/guest_firstboot.py

install -m 644 \
    "$SCRIPT_DIR/chmod777-firstboot.service" \
    /etc/systemd/system/chmod777-firstboot.service

echo "===== CONFIGURING SSH STARTUP ====="

install -d -m 755 \
    "/etc/systemd/system/${SSH_SERVICE}.d"

install -m 644 \
    "$SCRIPT_DIR/ssh-firstboot.conf" \
    "/etc/systemd/system/${SSH_SERVICE}.d/10-firstboot.conf"

if [[ "$ID" == "linuxmint" ]]; then

    echo "===== DISABLING SSH SOCKET ACTIVATION ====="

    systemctl disable ssh.socket
    systemctl mask ssh.socket

    echo "===== CONFIGURING LIGHTDM STARTUP ====="

    install -d -m 755 \
        /etc/systemd/system/lightdm.service.d

    install -m 644 \
        "$SCRIPT_DIR/ssh-firstboot.conf" \
        /etc/systemd/system/lightdm.service.d/10-firstboot.conf
fi

echo "===== RELOADING SYSTEMD ====="

systemctl daemon-reload

systemctl enable chmod777-firstboot.service
systemctl enable "$SSH_SERVICE"

echo "===== FIRSTBOOT INSTALLATION COMPLETE ====="

echo "Changes will take effect during the next boot."
echo "Do not reboot the master before generalization."

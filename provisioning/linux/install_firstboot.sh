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

for command in python3 ssh-keygen systemctl useradd; do
    if ! command -v "$command" >/dev/null 2>&1; then
        echo "Missing dependency: $command"
        exit 1
    fi
done

if [[ ! -x /usr/sbin/sshd ]]; then
    echo "OpenSSH server is not installed."
    exit 1
fi

install -d -m 755 /opt/chmod777

install -m 644 \
    "$SCRIPT_DIR/guest_firstboot.py" \
    /opt/chmod777/guest_firstboot.py

install -m 644 \
    "$SCRIPT_DIR/chmod777-firstboot.service" \
    /etc/systemd/system/chmod777-firstboot.service

install -d -m 755 \
    "/etc/systemd/system/${SSH_SERVICE}.d"

install -m 644 \
    "$SCRIPT_DIR/ssh-firstboot.conf" \
    "/etc/systemd/system/${SSH_SERVICE}.d/10-firstboot.conf"

systemctl daemon-reload

systemctl enable chmod777-firstboot.service

systemctl enable "$SSH_SERVICE"

echo "Secure first-boot installation completed."

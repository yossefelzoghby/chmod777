
#!/bin/sh

set -eu

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

if [ "$(id -u)" -ne 0 ]; then
    echo "Root privileges required."
    exit 1
fi

if [ "$(uname -s)" != "FreeBSD" ]; then
    echo "This script requires a FreeBSD guest."
    exit 1
fi

for command in python3 ssh-keygen sysrc pw; do
    if ! command -v "$command" >/dev/null 2>&1; then
        echo "Missing dependency: $command"
        exit 1
    fi
done

install -d -m 755 /opt/chmod777
install -d -m 755 /usr/local/etc/rc.d

install -m 644 \
    "$SCRIPT_DIR/guest_firstboot.py" \
    /opt/chmod777/guest_firstboot.py

install -m 755 \
    "$SCRIPT_DIR/chmod777_firstboot" \
    /usr/local/etc/rc.d/chmod777_firstboot

sysrc sshd_enable=NO

sysrc chmod777_firstboot_enable=YES

echo "===== FREEBSD INSTALLATION COMPLETED ====="
echo "First-boot service enabled."
echo "SSH disabled until successful provisioning."

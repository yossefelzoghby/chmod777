#!/usr/bin/env bash
set -euo pipefail
umask 022

if [[ $EUID != 0 || ${AUTHORIZED_KVM_LAB:-} != YES ]]; then

    echo 'Run only in the dedicated authorized lab.'

    exit 2

fi

REPO=$(cd -- "$(dirname -- "$0")/.." && pwd)

WORKER=chmod777-vm

ROOT=/var/lib/libvirt/images/chmod777

CODE=/opt/chmod777-virtualization

UNIT=/etc/systemd/system/chmod777-virtualization.service

SETTINGS="$ROOT/runtime/lab_settings.json"

id "$WORKER" >/dev/null

[[ -f "$SETTINGS" && ! -L "$SETTINGS" ]]

[[ $(stat -c '%u' "$SETTINGS") == 0 ]]

systemctl is-active --quiet libvirtd

runuser -u "$WORKER" -- test -r "$SETTINGS"

runuser -u "$WORKER" -- test -w "$ROOT/runtime"

runuser -u "$WORKER" -- test -w "$ROOT/instances"

# Install only reviewed Task 1 Python source.
# Run from a trusted, authorized checkout.

[[ ! -L "$CODE" ]]
[[ ! -L "$CODE/virtualization" ]]
[[ ! -L "$UNIT" ]]

if [[ -e "$CODE" ]]; then

    [[ $(stat -c '%u' "$CODE") == 0 ]]

fi

install -d \
    -o root \
    -g root \
    -m 0755 \
    "$CODE" \
    "$CODE/virtualization"

systemctl stop chmod777-virtualization.service \
    2>/dev/null || true

for file in "$REPO"/virtualization/*.py; do

    [[ -f "$file" && ! -L "$file" ]]

    install \
        -o root \
        -g root \
        -m 0644 \
        "$file" \
        "$CODE/virtualization/"

done

TMP=$(mktemp)

trap 'rm -f -- "$TMP"' EXIT

cat > "$TMP" <<'UNITFILE'
[Unit]
Description=chmod777 virtualization lifecycle reconciliation
After=libvirtd.service
Wants=libvirtd.service

[Service]
Type=simple
User=chmod777-vm
Group=chmod777-vm

WorkingDirectory=/opt/chmod777-virtualization

Environment=PYTHONDONTWRITEBYTECODE=1
Environment=PYTHONUNBUFFERED=1

ExecStart=/usr/bin/python3 -m virtualization.standalone_real_demo --settings /var/lib/libvirt/images/chmod777/runtime/lab_settings.json listen

Restart=always
RestartSec=5
TimeoutStopSec=15
UMask=0077

NoNewPrivileges=yes
PrivateTmp=yes

ProtectSystem=strict
ProtectHome=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes

RestrictSUIDSGID=yes
CapabilityBoundingSet=

ReadWritePaths=/var/lib/libvirt/images/chmod777/runtime /var/lib/libvirt/images/chmod777/instances

[Install]
WantedBy=multi-user.target
UNITFILE

install \
    -o root \
    -g root \
    -m 0644 \
    "$TMP" \
    "$UNIT"

systemctl daemon-reload

systemctl enable --now \
    chmod777-virtualization.service

systemctl is-active --quiet \
    chmod777-virtualization.service

echo 'Lifecycle worker service started.'

echo 'Inspect using: sudo journalctl -u chmod777-virtualization.service -n 100 --no-pager'

echo 'Service active does not prove that a guest has booted.'
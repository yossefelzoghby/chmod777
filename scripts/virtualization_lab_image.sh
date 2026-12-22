#!/usr/bin/env bash
set -euo pipefail
umask 077

if [[ $EUID != 0 || ${AUTHORIZED_KVM_LAB:-} != YES || $# != 2 ]]; then
    echo 'Usage: sudo env AUTHORIZED_KVM_LAB=YES bash scripts/virtualization_lab_image.sh TRUSTED_UBUNTU_QCOW2 VERIFIED_SHA256'
    exit 2
fi

IMAGE=$(realpath -e -- "$1")
EXPECTED=${2,,}

[[ -f "$IMAGE" && $EXPECTED =~ ^[0-9a-f]{64}$ ]]

for cmd in qemu-img virt-customize ssh-keygen python3 sha256sum; do

    command -v "$cmd" >/dev/null || {
        echo "Required command missing: $cmd"
        exit 1
    }

done

# Never modify the downloaded image.

OUT=$(mktemp -d /var/tmp/chmod777-image.XXXXXXXX)

SUCCESS=0

trap 'if [[ $SUCCESS == 0 ]]; then rm -rf -- "$OUT"; fi' EXIT

cp --sparse=always --reflink=never \
    -- "$IMAGE" "$OUT/ubuntu.qcow2"

ACTUAL=$(sha256sum "$OUT/ubuntu.qcow2" | cut -d ' ' -f 1)

[[ "$ACTUAL" == "$EXPECTED" ]] || {
    echo 'Source checksum mismatch.'
    exit 1
}

qemu-img info \
    -f qcow2 \
    --output=json \
    "$OUT/ubuntu.qcow2" > "$OUT/info.json"

python3 - "$OUT/info.json" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as stream:
    info = json.load(stream)

data = info.get(
    "format-specific",
    {},
).get("data", {})

if (
    info.get("format") != "qcow2"
    or info.get("backing-filename")
    or info.get("full-backing-filename")
    or data.get("data-file")
    or data.get("data-file-raw")
    or not 0 < info.get("virtual-size", 0) <= 30 * 1024**3
):
    raise SystemExit(
        "Unsupported or dependent base image."
    )
PY

qemu-img check -f qcow2 "$OUT/ubuntu.qcow2"

# Disposable lab credentials only.
# Do not reuse this image in production.

ssh-keygen -q -t ed25519 \
    -N '' \
    -f "$OUT/lab_id_ed25519"

ssh-keygen -q -t ed25519 \
    -N '' \
    -f "$OUT/ssh_host_ed25519_key"

printf 'chmod777-lab-guest %s\n' \
    "$(cut -d ' ' -f 1,2 "$OUT/ssh_host_ed25519_key.pub")" \
    > "$OUT/lab_known_hosts"

cat > "$OUT/prepare-guest.sh" <<'GUEST'
#!/bin/sh

set -eu

. /etc/os-release

[ "$ID" = ubuntu ]

command -v sshd
command -v netplan
command -v python3
command -v useradd

# The source image must already contain these packages.
# No package installation or network access inside the image.

if id labvm >/dev/null 2>&1; then
    echo 'Unexpected existing lab user.'
    exit 1
fi

useradd -m -s /bin/bash labvm

install -d \
    -m 0700 \
    -o labvm \
    -g labvm \
    /home/labvm/.ssh

install \
    -m 0600 \
    -o labvm \
    -g labvm \
    /root/lab-authorized.pub \
    /home/labvm/.ssh/authorized_keys

install -d -m 0755 /etc/cloud

touch /etc/cloud/cloud-init.disabled

# Configure DHCP only for the approved virtio test NIC.

install -d -m 0755 /etc/netplan

find /etc/netplan \
    -maxdepth 1 \
    -type f \
    -name '*.yaml' \
    -delete

cat > /etc/netplan/99-chmod777-lab.yaml <<'NETPLAN'
network:
  version: 2
  renderer: networkd
  ethernets:
    labnic:
      match:
        driver: virtio_net
      dhcp4: true
      dhcp6: false
NETPLAN

chmod 0600 /etc/netplan/99-chmod777-lab.yaml

netplan generate

install -d \
    -m 0755 \
    /etc/ssh/sshd_config.d \
    /run/sshd

install \
    -m 0600 \
    /root/lab-host-key \
    /etc/ssh/ssh_host_ed25519_key

install \
    -m 0644 \
    /root/lab-host-key.pub \
    /etc/ssh/ssh_host_ed25519_key.pub

cat > /etc/ssh/sshd_config.d/00-chmod777-lab.conf <<'SSH'
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
PubkeyAuthentication yes
AllowUsers labvm
HostKey /etc/ssh/ssh_host_ed25519_key
SSH

/usr/sbin/sshd -t

systemctl enable ssh.service

systemctl enable systemd-networkd.service

rm -f \
    /root/lab-authorized.pub \
    /root/lab-host-key \
    /root/lab-host-key.pub

GUEST

virt-customize \
    --no-network \
    --format qcow2 \
    -a "$OUT/ubuntu.qcow2" \
    --upload "$OUT/lab_id_ed25519.pub:/root/lab-authorized.pub" \
    --upload "$OUT/ssh_host_ed25519_key:/root/lab-host-key" \
    --upload "$OUT/ssh_host_ed25519_key.pub:/root/lab-host-key.pub" \
    --run "$OUT/prepare-guest.sh"

qemu-img check -f qcow2 "$OUT/ubuntu.qcow2"

SHA=$(sha256sum "$OUT/ubuntu.qcow2" | cut -d ' ' -f 1)

chmod 0600 "$OUT/lab_id_ed25519"

chmod 0444 "$OUT/ubuntu.qcow2"

rm -f \
    "$OUT/ssh_host_ed25519_key" \
    "$OUT/prepare-guest.sh"

SUCCESS=1

printf 'Prepared disposable image: %s\n' "$OUT"

printf 'Prepared SHA256: %s\n' "$SHA"

printf 'Next command:\n'

printf 'sudo env AUTHORIZED_KVM_LAB=YES bash scripts/virtualization_lab_prepare.sh %q %q %q %q labvm\n' \
    "$OUT/ubuntu.qcow2" \
    "$SHA" \
    "$OUT/lab_id_ed25519" \
    "$OUT/lab_known_hosts"

echo 'Guest boot and SSH authentication still need verification.'
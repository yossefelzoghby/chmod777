#!/usr/bin/env bash
set -euo pipefail
umask 077

ROOT=/var/lib/libvirt/images/chmod777
WORKER=chmod777-vm
REPO=$(cd -- "$(dirname -- "$0")/.." && pwd)

if [[ $EUID != 0 || $# != 5 || ${AUTHORIZED_KVM_LAB:-} != YES ]]; then
    echo 'Usage: sudo env AUTHORIZED_KVM_LAB=YES bash scripts/virtualization_lab_prepare.sh IMAGE SHA256 SSH_KEY KNOWN_HOSTS SSH_USER'
    exit 2
fi

# All inputs must be supplied by an authorized operator.
IMAGE=$(realpath -e -- "$1")
SHA=${2,,}
KEY=$(realpath -e -- "$3")
KNOWN=$(realpath -e -- "$4")
USER_NAME=$5

[[ $SHA =~ ^[0-9a-f]{64}$ && $USER_NAME =~ ^[a-z_][a-z0-9_-]{0,31}$ ]]
[[ -f $IMAGE && -f $KEY && -f $KNOWN ]]

bash "$REPO/scripts/virtualization_host_check.sh"

# No changes to existing templates, settings, or networks.
for path in \
    "$ROOT/templates/ubuntu.qcow2" \
    "$ROOT/runtime/lab_settings.json" \
    "$ROOT/runtime/lab_id_ed25519" \
    "$ROOT/runtime/lab_known_hosts"
do
    [[ ! -e $path && ! -L $path ]] || {
        echo "Existing lab data: $path"
        exit 1
    }
done

apt-get install -y python3-pytest openssh-client

ssh-keygen -F chmod777-lab-guest -f "$KNOWN" >/dev/null

# Validate the copied bytes.
TMP=$(mktemp -d)
trap 'rm -rf -- "$TMP"' EXIT

install -m 0444 -- "$IMAGE" "$TMP/image.qcow2"

ACTUAL=$(sha256sum "$TMP/image.qcow2" | cut -d ' ' -f 1)

[[ $ACTUAL == "$SHA" ]] || {
    echo 'Image checksum mismatch'
    exit 1
}

qemu-img info \
    -f qcow2 \
    --output=json \
    "$TMP/image.qcow2" > "$TMP/info.json"

/usr/bin/python3 - "$TMP/info.json" <<'PY'
import json
import sys

info = json.load(open(sys.argv[1]))

assert info['format'] == 'qcow2'

assert not (
    info.get('backing-filename')
    or info.get('full-backing-filename')
)

data = info.get('format-specific', {}).get('data', {})

assert not (
    data.get('data-file')
    or data.get('data-file-raw')
)

assert 0 < info['virtual-size'] <= 30 * 1024**3
PY

# Create isolated synthetic networks.
# Refuse existing names or overlapping routes.

/usr/bin/python3 - <<'PY'
import ipaddress
import json
import subprocess
import xml.etree.ElementTree as ET

import libvirt

conn = libvirt.open('qemu:///system')

if conn is None:
    raise SystemExit('Libvirt connection failed')

networks = [
    ('chmod777-lab', '192.168.241.0/24'),
    ('chmod777-lab-b', '192.168.242.0/24'),
]

existing = {
    net.name(): net
    for net in conn.listAllNetworks()
}

reserved = []

for net in existing.values():
    for ip in ET.fromstring(net.XMLDesc(0)).findall('ip'):
        if (
            ip.get('family', 'ipv4') == 'ipv4'
            and ip.get('address')
        ):
            mask = ip.get('prefix', ip.get('netmask'))

            if mask:
                reserved.append(
                    ipaddress.ip_network(
                        ip.get('address') + '/' + mask,
                        strict=False,
                    )
                )

routes = json.loads(
    subprocess.check_output([
        'ip', '-j', '-4',
        'route', 'show', 'table', 'all'
    ])
)

for name, cidr in networks:
    if name in existing:
        raise SystemExit('Existing network: ' + name)

    subnet = ipaddress.ip_network(cidr)

    if any(subnet.overlaps(other) for other in reserved):
        raise SystemExit(
            'Lab subnet overlaps existing Libvirt network: ' + cidr
        )

    for route in routes:
        dst = route.get('dst', 'default')

        if (
            dst != 'default'
            and subnet.overlaps(
                ipaddress.ip_network(dst, strict=False)
            )
        ):
            raise SystemExit(
                'Lab subnet overlaps existing route: ' + cidr
            )

for name, cidr in networks:
    subnet = ipaddress.ip_network(cidr)

    xml = f'''
    <network>
        <name>{name}</name>
        <ip address="{subnet[1]}" netmask="255.255.255.0">
            <dhcp>
                <range start="{subnet[20]}" end="{subnet[200]}"/>
            </dhcp>
        </ip>
    </network>
    '''

    net = conn.networkDefineXML(xml)

    net.create()
    net.setAutostart(1)

    print('Isolated lab network:', name, cidr)

conn.close()
PY

install -o root -g root -m 0444 \
    -- "$TMP/image.qcow2" \
    "$ROOT/templates/ubuntu.qcow2"

install -o "$WORKER" -g "$WORKER" -m 0600 \
    -- "$KEY" \
    "$ROOT/runtime/lab_id_ed25519"

install -o root -g root -m 0444 \
    -- "$KNOWN" \
    "$ROOT/runtime/lab_known_hosts"

/usr/bin/python3 - \
    "$REPO/virtualization/lab_settings.example.json" \
    "$TMP/settings.json" \
    "$SHA" \
    "$USER_NAME" <<'PY'

import json
import sys

settings = json.load(open(sys.argv[1]))

settings['approved_templates']['ubuntu']['sha256'] = (
    sys.argv[3]
)

settings['lab_ssh'] = {
    'user': sys.argv[4],
    'identity_file': (
        settings['storage_root']
        + '/runtime/lab_id_ed25519'
    ),
    'known_hosts': (
        settings['storage_root']
        + '/runtime/lab_known_hosts'
    ),
    'host_alias': 'chmod777-lab-guest',
}

with open(sys.argv[2], 'w') as out:
    json.dump(settings, out, indent=2)
PY

install -o root -g "$WORKER" -m 0440 \
    -- "$TMP/settings.json" \
    "$ROOT/runtime/lab_settings.json"

echo 'Lab inputs installed.'
echo 'Boot and security acceptance tests are still required.'
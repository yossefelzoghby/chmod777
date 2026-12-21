#!/usr/bin/env bash

set -euo pipefail

umask 077

if [[ $EUID != 0 || ${AUTHORIZED_KVM_LAB:-} != YES || $# != 4 ]]; then

    echo 'Usage: sudo env AUTHORIZED_KVM_LAB=YES bash scripts/virtualization_lab_add_template.sh OS_ID TRUSTED_QCOW2 VERIFIED_SHA256 FIRMWARE'

    echo 'OS_ID: freebsd or windows-11; FIRMWARE: bios or uefi (Windows 11 requires uefi).'

    exit 2

fi

OS_ID=$1

IMAGE=$(realpath -e -- "$2")

SHA=${3,,}

FIRMWARE=$4

ROOT=/var/lib/libvirt/images/chmod777

SETTINGS="$ROOT/runtime/lab_settings.json"

WORKER=chmod777-vm

DEST="$ROOT/templates/$OS_ID.qcow2"

[[ "$OS_ID" == freebsd || "$OS_ID" == windows-11 ]]

[[ "$FIRMWARE" == bios || "$FIRMWARE" == uefi ]]

[[ "$OS_ID" != windows-11 || "$FIRMWARE" == uefi ]]

[[ -f "$IMAGE" && $SHA =~ ^[0-9a-f]{64}$ ]]

[[ -f "$SETTINGS" && ! -L "$SETTINGS" ]]

[[ "$(stat -c '%u' "$SETTINGS")" == 0 ]]

[[ -d "$ROOT/templates" && ! -L "$ROOT/templates" ]]

[[ "$(stat -c '%u' "$ROOT/templates")" == 0 ]]

[[ "$(stat -c '%a' "$ROOT/templates")" == 755 ]]

id "$WORKER" >/dev/null

if systemctl is-active --quiet chmod777-virtualization.service; then

    echo 'Stop the dedicated lifecycle worker before adding a template.'

    exit 1

fi

# Lab maintenance only.
# No other operator may run management commands during import.

exec 9>"$ROOT/templates/.lab-import.lock"

flock -x 9

[[ ! -e "$DEST" && ! -L "$DEST" ]] || {

    echo 'Existing template will not be overwritten.'

    exit 1

}

TMP=$(mktemp -d "$ROOT/templates/.import.XXXXXXXX")

trap 'rm -rf -- "$TMP"' EXIT

cp \
    --sparse=always \
    --reflink=never \
    -- "$IMAGE" "$TMP/image.qcow2"

ACTUAL=$(sha256sum "$TMP/image.qcow2" | cut -d ' ' -f 1)

[[ "$ACTUAL" == "$SHA" ]] || {

    echo 'Source checksum mismatch.'

    exit 1

}

qemu-img info \
    -f qcow2 \
    --output=json \
    "$TMP/image.qcow2" > "$TMP/info.json"

python3 - "$SETTINGS" "$TMP" "$DEST" "$OS_ID" "$SHA" "$FIRMWARE" <<'PY'

import grp
import json
import os
import subprocess
import sys
import tempfile

from pathlib import Path

settings_path, work, destination, os_id, checksum, firmware = sys.argv[1:]

settings_path = Path(settings_path)

work = Path(work)

destination = Path(destination)

with (work / "info.json").open(encoding="utf-8") as stream:
    info = json.load(stream)

data = info.get(
    "format-specific",
    {},
).get("data", {})

size = info.get("virtual-size")

if (
    info.get("format") != "qcow2"
    or info.get("backing-filename")
    or info.get("full-backing-filename")
    or data.get("data-file")
    or data.get("data-file-raw")
    or type(size) is not int
    or not 0 < size <= 2048 * 1024**3
):

    raise SystemExit(
        "Only independent QCOW2 templates are accepted."
    )

subprocess.run(
    [
        "/usr/bin/qemu-img",
        "check",
        "-f",
        "qcow2",
        str(work / "image.qcow2"),
    ],
    check=True,
)

disk_gib = (
    size + 1024**3 - 1
) // 1024**3

with settings_path.open(encoding="utf-8") as stream:

    settings = json.load(stream)

templates = settings["approved_templates"]

if os_id in templates:

    raise SystemExit(
        "Existing profile will not be overwritten."
    )

windows = os_id == "windows-11"

templates[os_id] = {

    "approved": True,

    "filename": destination.name,

    "sha256": checksum,

    "firmware": firmware,

    "secure_boot": windows,

    "tpm": windows,

    "disk_bus": (
        "sata"
        if windows
        else "virtio"
    ),

    "network_model": (
        "e1000e"
        if windows
        else "virtio"
    ),

    "ssh_supported": False,

    "vnc_supported": True,

    "min_vcpu": (
        2
        if windows
        else 1
    ),

    "min_ram_mib": (
        4096
        if windows
        else 1024
    ),

    "min_disk_gib": max(
        64 if windows else 10,
        disk_gib,
    ),
}


def sync_dir(path):

    fd = os.open(
        path,
        os.O_RDONLY | os.O_DIRECTORY,
    )

    try:

        os.fsync(fd)

    finally:

        os.close(fd)


image = work / "image.qcow2"

os.chown(image, 0, 0)

os.chmod(image, 0o444)

with image.open("rb") as stream:

    os.fsync(stream.fileno())

# Publish verified image without overwriting existing files.

os.link(image, destination)

image.unlink()

sync_dir(destination.parent)

# Publish the private lab settings atomically.

fd, temporary = tempfile.mkstemp(
    prefix=".lab-settings-",
    dir=settings_path.parent,
)

try:

    with os.fdopen(
        fd,
        "w",
        encoding="utf-8",
    ) as stream:

        os.fchown(
            stream.fileno(),
            0,
            grp.getgrnam("chmod777-vm").gr_gid,
        )

        os.fchmod(
            stream.fileno(),
            0o440,
        )

        json.dump(
            settings,
            stream,
            indent=2,
            allow_nan=False,
        )

        stream.flush()

        os.fsync(stream.fileno())

    os.replace(
        temporary,
        settings_path,
    )

    sync_dir(
        settings_path.parent
    )

finally:

    if os.path.lexists(temporary):

        os.unlink(temporary)

print("Approved lab configuration:", os_id)

print(
    json.dumps(
        templates[os_id],
        indent=2,
    )
)

print(
    "Image boot, firmware behavior and guest compatibility still need verification."
)

PY

echo 'Template registered for Task 1 local lab only.'

echo 'Restart the lifecycle worker after maintenance if it was enabled.'
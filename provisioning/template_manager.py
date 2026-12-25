
import uuid
import tempfile
import os
import re
import subprocess
import json
import stat

from pathlib import Path

from provisioning.catalog_manager import get_template
from provisioning.image_manager import (
    initialize_storage,
    TEMPLATES_DIR,
    INSTANCES_DIR,
    calculate_sha256
)


def get_template_path(os_id):
    get_template(os_id)
    initialize_storage()

    path = TEMPLATES_DIR / f"{os_id}.qcow2"

    if path.is_symlink():
        raise ValueError("Symbolic links are not allowed.")

    return path


def get_disk_info(file_path):
    path = Path(file_path)

    if path.is_symlink() or not path.is_file():
        raise ValueError("Invalid disk image.")

    result = subprocess.run(
        [
            "qemu-img",
            "info",
            "--output=json",
            "-f",
            "qcow2",
            str(path.resolve())
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=30
    )

    return json.loads(result.stdout)


def validate_template_disk(os_id):
    path = get_template_path(os_id)

    if not path.is_file():
        raise FileNotFoundError("Template disk not found.")

    info = get_disk_info(path)

    if info.get("format") != "qcow2":
        raise ValueError("Unsupported template format.")

    if (
        info.get("backing-filename")
        or info.get("full-backing-filename")
    ):
        raise ValueError("Unexpected backing file.")

    specific = info.get("format-specific", {}).get("data", {})

    if specific.get("data-file"):
        raise ValueError("External data files are forbidden.")

    if info.get("encrypted"):
        raise ValueError("Encrypted templates are unsupported.")

    minimum_size = (
        get_template(os_id)["resources"]["disk_gib"]
        * 1024 ** 3
    )

    if info.get("virtual-size", 0) < minimum_size:
        raise ValueError("Template disk size is insufficient.")

    return info


def verify_template(os_id, expected_checksum):
    if not isinstance(expected_checksum, str):
        raise ValueError("Invalid checksum.")

    if not re.fullmatch(
        r"[a-fA-F0-9]{64}", expected_checksum
    ):
        raise ValueError("Invalid SHA-256 checksum.")

    path = get_template_path(os_id)
    info = validate_template_disk(os_id)

    actual_checksum = calculate_sha256(path)

    read_only = not bool(
        path.stat().st_mode & (
            stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH
        )
    )

    integrity_verified = (
        actual_checksum == expected_checksum.lower()
    )

    return {
        "os_id": os_id,
        "format": info["format"],
        "sha256": actual_checksum,
        "virtual_size": info["virtual-size"],
        "read_only": read_only,
        "integrity_verified": integrity_verified,
        "disk_validation_passed": (
            integrity_verified and read_only
        ),
        "approved_for_deployment": False
    }


def validate_vm_id(vm_id):
    """Validate a unique VM identifier."""

    if not isinstance(vm_id, str):
        raise ValueError("Invalid VM identifier.")

    try:
        parsed = uuid.UUID(vm_id)
    except ValueError:
        raise ValueError("Invalid VM identifier.")

    if str(parsed) != vm_id:
        raise ValueError("Invalid VM identifier format.")

    return vm_id


def get_instance_path(vm_id):
    validate_vm_id(vm_id)
    initialize_storage()

    path = INSTANCES_DIR / f"{vm_id}.qcow2"

    if path.is_symlink():
        raise ValueError("Symbolic links are not allowed.")

    return path


def create_instance_disk(
    vm_id,
    os_id,
    expected_checksum,
    disk_gib
):
    """Create an independent copy-on-write instance disk."""

    validate_vm_id(vm_id)

    if type(disk_gib) is not int or disk_gib <= 0:
        raise ValueError("Invalid disk size.")

    verification = verify_template(
        os_id,
        expected_checksum
    )

    if not verification["disk_validation_passed"]:
        raise ValueError("Template verification failed.")

    if disk_gib * 1024 ** 3 < verification["virtual_size"]:
        raise ValueError("Instance disk is too small.")

    base_path = get_template_path(os_id).resolve()
    destination = get_instance_path(vm_id)

    if destination.exists():
        raise FileExistsError("Instance already exists.")

    with tempfile.TemporaryDirectory(
        dir=INSTANCES_DIR
    ) as directory:

        temporary_path = Path(directory) / "instance.qcow2"

        subprocess.run(
            [
                "qemu-img",
                "create",
                "-f", "qcow2",
                "-F", "qcow2",
                "-b", str(base_path),
                str(temporary_path),
                f"{disk_gib}G"
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=60
        )

        info = get_disk_info(temporary_path)

        if info.get("full-backing-filename") != str(base_path):
            raise ValueError("Invalid backing file.")

        if info.get("virtual-size") != disk_gib * 1024 ** 3:
            raise ValueError("Unexpected instance disk size.")

        if calculate_sha256(base_path) != verification["sha256"]:
            raise ValueError("Master template changed.")

        temporary_path.chmod(0o600)

        os.link(temporary_path, destination)

    return {
        "vm_id": vm_id,
        "os_id": os_id,
        "disk_path": str(destination),
        "format": "qcow2",
        "disk_gib": disk_gib,
        "template_sha256": verification["sha256"],
        "status": "prepared",
        "approved_for_deployment": False
    }

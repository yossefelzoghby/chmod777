import json
import os
import tempfile
import subprocess

from pathlib import Path

from provisioning.image_manager import (
    STORAGE_ROOT,
    initialize_storage
)

from provisioning.linux.firstboot import (
    generate_firstboot_config
)


FIRSTBOOT_DIR = STORAGE_ROOT / "linux_firstboot"


def initialize_firstboot_storage():
    initialize_storage()

    if FIRSTBOOT_DIR.is_symlink():
        raise ValueError("Symbolic links are not allowed.")

    FIRSTBOOT_DIR.mkdir(mode=0o700, exist_ok=True)
    FIRSTBOOT_DIR.chmod(0o700)

    return FIRSTBOOT_DIR


def create_firstboot_seed(
    vm_id,
    os_id,
    hostname,
    username,
    ssh_public_key,
    *,
    desktop_password_hash=None
):
    config = generate_firstboot_config(
        vm_id,
        os_id,
        hostname,
        username,
        ssh_public_key,
        desktop_password_hash=desktop_password_hash
    )

    initialize_firstboot_storage()

    destination = FIRSTBOOT_DIR / f"{vm_id}-firstboot.iso"

    if destination.exists() or destination.is_symlink():
        raise FileExistsError("First-boot seed already exists.")

    with tempfile.TemporaryDirectory(
        dir=FIRSTBOOT_DIR
    ) as directory:

        root = Path(directory)

        config_file = root / "firstboot.json"
        seed_file = root / "seed.iso"

        with open(
            config_file,
            "x",
            encoding="utf-8",
            opener=lambda path, flags: os.open(
                path, flags, 0o600
            )
        ) as file:
            json.dump(config, file, indent=2)

        subprocess.run(
            [
                "genisoimage",
                "-quiet",
                "-V", "CHMOD777",
                "-J",
                "-R",
                "-o", str(seed_file),
                str(config_file)
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=60
        )

        seed_file.chmod(0o600)

        os.link(seed_file, destination)

    return {
        "vm_id": vm_id,
        "os_id": os_id,
        "seed_path": str(destination),
        "provisioning_method": "linux_firstboot",
        "status": "prepared",
        "approved_for_deployment": False
    }
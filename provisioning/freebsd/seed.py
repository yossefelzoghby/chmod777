
import json
import os
import tempfile
import subprocess

from pathlib import Path

from provisioning.image_manager import (
    STORAGE_ROOT,
    initialize_storage
)

from provisioning.freebsd.firstboot import (
    generate_freebsd_config
)


FREEBSD_SEED_DIR = STORAGE_ROOT / "freebsd_firstboot"


def initialize_freebsd_storage():
    initialize_storage()

    if FREEBSD_SEED_DIR.is_symlink():
        raise ValueError("Symbolic links are not allowed.")

    FREEBSD_SEED_DIR.mkdir(mode=0o700, exist_ok=True)
    FREEBSD_SEED_DIR.chmod(0o700)

    return FREEBSD_SEED_DIR


def create_freebsd_seed(
    vm_id,
    hostname,
    username,
    ssh_public_key,
    *,
    desktop_password_hash=None
):
    config = generate_freebsd_config(
        vm_id,
        hostname,
        username,
        ssh_public_key,
        desktop_password_hash=desktop_password_hash
    )

    initialize_freebsd_storage()

    destination = FREEBSD_SEED_DIR / f"{vm_id}-freebsd.iso"

    if destination.exists() or destination.is_symlink():
        raise FileExistsError("FreeBSD seed already exists.")

    with tempfile.TemporaryDirectory(
        dir=FREEBSD_SEED_DIR
    ) as directory:

        root = Path(directory)

        config_file = root / "firstboot.json"
        seed_file = root / "seed.iso"

        with open(
            config_file,
            "x",
            encoding="utf-8",
            opener=lambda path, flags: os.open(path, flags, 0o600)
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
        "os_id": "freebsd",
        "seed_path": str(destination),
        "provisioning_method": "freebsd_firstboot",
        "status": "prepared",
        "approved_for_deployment": False
    }

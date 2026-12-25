
import json
import os
import tempfile
import subprocess

from pathlib import Path

from provisioning.image_manager import (
    STORAGE_ROOT,
    initialize_storage
)

from provisioning.bedrock.firstboot import (
    generate_bedrock_config
)


BEDROCK_SEED_DIR = STORAGE_ROOT / "bedrock_firstboot"


def initialize_bedrock_storage():

    initialize_storage()

    if BEDROCK_SEED_DIR.is_symlink():
        raise ValueError("Symbolic links are not allowed.")

    BEDROCK_SEED_DIR.mkdir(
        mode=0o700,
        exist_ok=True
    )

    BEDROCK_SEED_DIR.chmod(0o700)

    return BEDROCK_SEED_DIR


def create_bedrock_seed(
    vm_id,
    hostname,
    username,
    ssh_public_key,
    *,
    desktop_password_hash=None
):

    config = generate_bedrock_config(
        vm_id,
        hostname,
        username,
        ssh_public_key,
        desktop_password_hash=desktop_password_hash
    )

    initialize_bedrock_storage()

    destination = BEDROCK_SEED_DIR / f"{vm_id}-bedrock.iso"

    if destination.exists() or destination.is_symlink():
        raise FileExistsError("Bedrock seed already exists.")

    with tempfile.TemporaryDirectory(
        dir=BEDROCK_SEED_DIR
    ) as directory:

        root = Path(directory)

        config_file = root / "firstboot.json"
        seed_file = root / "seed.iso"

        config_file.write_text(
            json.dumps(config, indent=2),
            encoding="utf-8"
        )

        config_file.chmod(0o600)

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
        "os_id": "bedrock-linux",
        "seed_path": str(destination),
        "provisioning_method": "bedrock_firstboot",
        "status": "prepared",
        "approved_for_deployment": False
    }

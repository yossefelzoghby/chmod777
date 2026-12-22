
import os
import tempfile
import subprocess

from pathlib import Path

from provisioning.windows.offline import publish_file

from provisioning.image_manager import (
    STORAGE_ROOT,
    initialize_storage
)

from provisioning.windows.unattend import (
    generate_unattend_xml
)


WINDOWS_SEED_DIR = STORAGE_ROOT / "windows_firstboot"


def initialize_windows_storage():
    initialize_storage()

    if WINDOWS_SEED_DIR.is_symlink():
        raise ValueError("Symbolic links are not allowed.")

    WINDOWS_SEED_DIR.mkdir(
        mode=0o700,
        exist_ok=True
    )

    WINDOWS_SEED_DIR.chmod(0o700)

    return WINDOWS_SEED_DIR


def create_windows_seed(
    vm_id,
    os_id,
    computer_name,
    username
):
    config = generate_unattend_xml(
        vm_id,
        os_id,
        computer_name,
        username
    )

    initialize_windows_storage()

    destination = WINDOWS_SEED_DIR / f"{vm_id}-windows.iso"

    if destination.exists() or destination.is_symlink():
        raise FileExistsError("Windows seed already exists.")

    with tempfile.TemporaryDirectory(
        dir=WINDOWS_SEED_DIR
    ) as directory:

        root = Path(directory)

        answer_file = root / "Autounattend.xml"
        seed_file = root / "seed.iso"

        descriptor = os.open(
            answer_file,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL,
            0o600
        )

        with os.fdopen(
            descriptor,
            "w",
            encoding="utf-8"
        ) as file:

            file.write(config["xml_content"])

        subprocess.run(
            [
                "genisoimage",
                "-quiet",
                "-V", "CHMOD777",
                "-J",
                "-R",
                "-o", str(seed_file),
                str(answer_file)
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=60
        )

        seed_file.chmod(0o600)

        publish_file(seed_file, destination)

    return {
        "vm_id": vm_id,
        "os_id": os_id,
        "computer_name": config["computer_name"],
        "username": config["username"],
        "seed_path": str(destination),
        "password": config["password"],
        "provisioning_method": "windows_sysprep",
        "contains_sensitive_data": True,
        "status": "prepared",
        "approved_for_deployment": False
    }

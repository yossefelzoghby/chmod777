
import os
import shutil
import tempfile

from pathlib import Path

from provisioning.windows.offline import publish_file

from provisioning.catalog_manager import get_template
from provisioning.template_manager import validate_vm_id
from provisioning.image_manager import STORAGE_ROOT


FIRMWARE_DIR = STORAGE_ROOT / "firmware"

OVMF_DIR = Path("/usr/share/OVMF")


def prepare_windows_firmware(vm_id, os_id):

    validate_vm_id(vm_id)

    template = get_template(os_id)

    if template["provisioning_method"] != "windows_sysprep":
        raise ValueError("Windows operating system required.")

    if template["firmware"] != "uefi":
        raise ValueError("UEFI firmware required.")

    secure_boot = template["secure_boot"]

    if secure_boot:

        firmware_code = OVMF_DIR / "OVMF_CODE_4M.ms.fd"

        firmware_variables = OVMF_DIR / "OVMF_VARS_4M.ms.fd"

    else:

        firmware_code = OVMF_DIR / "OVMF_CODE_4M.fd"

        firmware_variables = OVMF_DIR / "OVMF_VARS_4M.fd"

    for path in [firmware_code, firmware_variables]:

        if not path.is_file():
            raise FileNotFoundError(
                f"Missing firmware file: {path}"
            )

    if FIRMWARE_DIR.is_symlink():
        raise ValueError("Symbolic links are not allowed.")

    FIRMWARE_DIR.mkdir(
        parents=True,
        mode=0o700,
        exist_ok=True
    )

    FIRMWARE_DIR.chmod(0o700)

    destination = FIRMWARE_DIR / f"{vm_id}-vars.fd"

    if destination.exists() or destination.is_symlink():
        raise FileExistsError("VM firmware already exists.")

    with tempfile.TemporaryDirectory(
        dir=FIRMWARE_DIR
    ) as directory:

        temporary_file = Path(directory) / "vars.fd"

        shutil.copyfile(
            firmware_variables,
            temporary_file
        )

        temporary_file.chmod(0o600)

        publish_file(
            temporary_file,
            destination,
            firmware_variables.stat().st_size
        )

    return {
        "vm_id": vm_id,
        "os_id": os_id,
        "firmware": "uefi",
        "firmware_code": str(firmware_code.resolve()),
        "nvram_path": str(destination),
        "secure_boot": secure_boot,
        "tpm_required": template["tpm"],
        "tpm_version": template.get("tpm_version"),
        "status": "prepared",
        "approved_for_deployment": False
    }

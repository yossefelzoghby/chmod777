
import shutil
import subprocess

from pathlib import Path

from provisioning.catalog_manager import get_template
from provisioning.template_manager import validate_vm_id

from provisioning.image_manager import (
    STORAGE_ROOT,
    initialize_storage
)


TPM_DIR = STORAGE_ROOT / "tpm"


def prepare_windows_tpm(vm_id, os_id):

    validate_vm_id(vm_id)

    template = get_template(os_id)

    if template["provisioning_method"] != "windows_sysprep":
        raise ValueError("Windows operating system required.")

    if not template["tpm"]:
        return {
            "vm_id": vm_id,
            "os_id": os_id,
            "tpm_required": False,
            "state_path": None,
            "status": "not_required",
            "approved_for_deployment": False
        }

    if template.get("tpm_version") != "2.0":
        raise ValueError("Unsupported TPM version.")

    executable = shutil.which("swtpm")

    if executable is None:
        raise RuntimeError("Software TPM emulator not installed.")

    subprocess.run(
        [executable, "--version"],
        capture_output=True,
        text=True,
        check=True,
        timeout=10
    )

    initialize_storage()

    if TPM_DIR.is_symlink():
        raise ValueError("Symbolic links are not allowed.")

    TPM_DIR.mkdir(
        mode=0o700,
        exist_ok=True
    )

    TPM_DIR.chmod(0o700)

    state_directory = TPM_DIR / vm_id

    if state_directory.exists() or state_directory.is_symlink():
        raise FileExistsError("TPM state already exists.")

    state_directory.mkdir(
        mode=0o700,
        exist_ok=False
    )

    return {
        "vm_id": vm_id,
        "os_id": os_id,
        "tpm_required": True,
        "tpm_version": "2.0",
        "tpm_model": "tpm-crb",
        "backend": "emulator",
        "state_path": str(state_directory),
        "status": "storage_prepared",
        "approved_for_deployment": False
    }

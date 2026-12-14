from provisioning.template_manager import create_instance_disk

from provisioning.catalog_manager import validate_profile

from pathlib import Path

from provisioning.windows.identity import (
    generate_windows_identity
)

from provisioning.windows.seed import (
    create_windows_seed
)

from provisioning.windows.firmware import (
    prepare_windows_firmware
)

from provisioning.windows.tpm import (
    prepare_windows_tpm
)


def prepare_windows_instance(
    vm_id,
    os_id,
    computer_name,
    username
):

    identity = generate_windows_identity(
        vm_id,
        os_id,
        computer_name,
        username
    )

    seed = None
    firmware = None
    tpm = None

    try:

        firmware = prepare_windows_firmware(
            vm_id,
            os_id
        )

        tpm = prepare_windows_tpm(
            vm_id,
            os_id
        )

        seed = create_windows_seed(
            vm_id,
            os_id,
            computer_name,
            username
        )

        return {
            "vm_id": vm_id,
            "os_id": os_id,
            "computer_name": identity["computer_name"],
            "username": identity["username"],
            "seed_path": seed["seed_path"],
            "firmware_code": firmware["firmware_code"],
            "nvram_path": firmware["nvram_path"],
            "secure_boot": firmware["secure_boot"],
            "tpm_required": tpm["tpm_required"],
            "tpm_version": tpm.get("tpm_version"),
            "tpm_state_path": tpm["state_path"],
            "password": seed["password"],
            "contains_sensitive_data": True,
            "provisioning_method": "windows_sysprep",
            "status": "prepared",
            "test_only": True,
            "approved_for_deployment": False
        }

    except Exception:

        if seed is not None:
            Path(
                seed["seed_path"]
            ).unlink(missing_ok=True)

        if tpm is not None and tpm["state_path"]:
            Path(
                tpm["state_path"]
            ).rmdir()

        if firmware is not None:
            Path(
                firmware["nvram_path"]
            ).unlink(missing_ok=True)

        raise


def prepare_windows_test_vm(
    vm_id,
    os_id,
    computer_name,
    username,
    resources,
    expected_checksum
):

    identity = generate_windows_identity(
        vm_id,
        os_id,
        computer_name,
        username
    )

    validation = validate_profile(
        os_id,
        resources
    )

    if not validation["valid"]:
        raise ValueError("Invalid Windows resource allocation.")

    disk = None

    try:

        disk = create_instance_disk(
            vm_id=vm_id,
            os_id=os_id,
            expected_checksum=expected_checksum,
            disk_gib=resources["disk_gib"]
        )

        artifacts = prepare_windows_instance(
            vm_id=vm_id,
            os_id=os_id,
            computer_name=identity["computer_name"],
            username=identity["username"]
        )

        return {
            **artifacts,
            "resources": resources.copy(),
            "disk_path": disk["disk_path"],
            "status": "prepared",
            "test_only": True,
            "approved_for_deployment": False
        }

    except Exception:

        if disk is not None:
            Path(
                disk["disk_path"]
            ).unlink(missing_ok=True)

        raise

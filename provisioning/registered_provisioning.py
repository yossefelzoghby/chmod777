from pathlib import Path

from provisioning.catalog_manager import (
    get_template,
    validate_profile
)

from provisioning.template_manager import validate_vm_id

from provisioning.template_registry import (
    load_registered_template
)

from provisioning.provisioning_manager import (
    validate_trusted_context,
    prepare_test_instance
)

from provisioning.windows.identity import (
    validate_computer_name,
    validate_windows_username
)

from provisioning.windows.manager import (
    prepare_windows_test_vm
)


SUPPORTED_METHODS = {
    "cloud_init",
    "linux_firstboot",
    "freebsd_firstboot",
    "bedrock_firstboot",
    "windows_sysprep"
}


def validate_registered_request(
    vm_id,
    os_id,
    identity_config,
    trusted_context
):

    validate_vm_id(vm_id)

    owner_id = validate_trusted_context(trusted_context)

    template = get_template(os_id)

    if template.get("verification_status") != "locally_verified":
        raise ValueError("Operating system is not locally verified.")

    method = template["provisioning_method"]

    if method not in SUPPORTED_METHODS:
        raise ValueError("Unsupported provisioning method.")

    if method == "windows_sysprep" and os_id not in {
        "windows-10", "windows-11"
    }:
        raise ValueError("Windows configuration is deferred.")

    resources = trusted_context.get("resources")

    if not isinstance(resources, dict):
        raise ValueError("Invalid resource configuration.")

    if not validate_profile(os_id, resources)["valid"]:
        raise ValueError("Invalid resource allocation.")

    if not isinstance(identity_config, dict):
        raise ValueError("Invalid guest identity.")

    if method == "windows_sysprep":

        allowed_fields = {
            "hostname",
            "username"
        }

    else:

        allowed_fields = {
            "hostname",
            "username",
            "ssh_public_key",
            "desktop_password_hash"
        }

    if set(identity_config) - allowed_fields:
        raise ValueError("Unexpected guest identity fields.")

    return {
        "owner_id": owner_id,
        "template": template,
        "method": method,
        "resources": {
            field: resources[field]
            for field in ("vcpu", "ram_mib", "disk_gib")
        }
    }


def cleanup_windows_artifacts(result):

    failed = False

    for key in (
        "seed_path",
        "nvram_path",
        "disk_path"
    ):

        path = result.get(key)

        if path:

            try:

                Path(path).unlink(missing_ok=True)

            except OSError:

                failed = True

    tpm_state = result.get("tpm_state_path")

    if tpm_state:

        try:
            Path(tpm_state).rmdir()

        except FileNotFoundError:
            pass

        except OSError:
            failed = True

    if failed:

        raise RuntimeError(
            "Artifact cleanup requires operator reconciliation."
        )


def prepare_registered_instance(
    vm_id,
    os_id,
    identity_config,
    trusted_context,
    *,
    credential_sink=None
):
    """
    Prepare a registered development VM.

    This is a trusted internal worker interface,
    not a public API or a production approval mechanism.
    """

    request = validate_registered_request(
        vm_id,
        os_id,
        identity_config,
        trusted_context
    )

    owner_id = request["owner_id"]
    resources = request["resources"]
    method = request["method"]
    template = request["template"]

    if method == "windows_sysprep":

        if not callable(credential_sink):
            raise ValueError(
                "Trusted credential delivery is required."
            )

        computer_name = validate_computer_name(
            identity_config.get("hostname")
        )

        username = validate_windows_username(
            identity_config.get("username")
        )

    registered = load_registered_template(os_id)

    checksum = registered["sha256"]

    if method == "windows_sysprep":

        result = prepare_windows_test_vm(
            vm_id=vm_id,
            os_id=os_id,
            computer_name=computer_name,
            username=username,
            resources=resources,
            expected_checksum=checksum
        )

        password = result.pop("password", None)

        try:

            if os_id == "windows-11":

                if result.get("secure_boot") is not True:
                    raise ValueError("Secure Boot is required.")

                if result.get("tpm_required") is not True:
                    raise ValueError("TPM is required.")

                if result.get("tpm_version") != "2.0":
                    raise ValueError("TPM 2.0 is required.")

                tpm_state = result.get("tpm_state_path")

                if not tpm_state:
                    raise ValueError("Missing TPM state directory.")

                state_path = Path(tpm_state)

                if (
                    state_path.is_symlink()
                    or not state_path.is_dir()
                ):
                    raise ValueError("Invalid TPM state directory.")

                if not result.get("firmware_code"):
                    raise ValueError("Missing UEFI firmware.")

                if not result.get("nvram_path"):
                    raise ValueError("Missing UEFI NVRAM.")

                if result.get("seed_path") is not None:
                    raise ValueError(
                        "Windows 11 requires offline provisioning."
                    )

            if not isinstance(password, str) or not password:

                raise ValueError(
                    "Missing generated guest credential."
                )

            credential_sink(
                owner_id,
                vm_id,
                password
            )

        except Exception:

            cleanup_windows_artifacts(result)

            raise RuntimeError(
                "Windows credential delivery failed."
            ) from None

        finally:

            password = None

        result["hostname"] = computer_name

    else:

        context = {
            "owner_id": owner_id,
            "resources": resources.copy()
        }

        result = prepare_test_instance(
            vm_id=vm_id,
            os_id=os_id,
            identity_config=identity_config,
            trusted_context=context,
            expected_checksum=checksum
        )

    response = {
        "vm_id": vm_id,
        "owner_id": owner_id,
        "os_id": os_id,
        "hostname": result["hostname"],
        "resources": resources.copy(),
        "disk_path": result["disk_path"],
        "seed_path": result.get("seed_path"),
        "provisioning_method": method,
        "template_sha256": checksum,
        "firmware": template["firmware"],
        "firmware_verification": (
            template["firmware_verification"]
        ),
        "secure_boot": template["secure_boot"],
        "tpm_required": template["tpm"],
        "status": "prepared",
        "test_only": True,
        "approved_for_deployment": False
    }

    if method == "windows_sysprep":

        response.update({
            "firmware_code": result["firmware_code"],
            "nvram_path": result["nvram_path"],
            "tpm_state_path": result.get("tpm_state_path"),
            "tpm_version": result.get("tpm_version"),
            "credential_delivery": "delegated_to_trusted_sink"
        })

    return response

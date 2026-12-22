
import uuid

from pathlib import Path

from provisioning.seed_manager import (
    create_provisioning_seed,
    is_method_supported,
    supports_desktop_password
)

from provisioning.catalog_manager import (
    list_templates,
    get_template,
    validate_profile,
    is_available
)

from provisioning.template_manager import (
    create_instance_disk,
    validate_vm_id,
    verify_template
)

from provisioning.cloud_init.generator import (
    validate_hostname,
    validate_username,
    validate_ssh_key,
    validate_desktop_password_hash
)


def validate_trusted_context(trusted_context):
    """Validate trusted server-side context."""

    if not isinstance(trusted_context, dict):
        raise ValueError("Invalid trusted context.")

    owner_id = trusted_context.get("owner_id")

    if not isinstance(owner_id, str):
        raise ValueError("Missing owner identifier.")

    try:
        parsed = uuid.UUID(owner_id)
    except ValueError:
        raise ValueError("Invalid owner identifier.")

    if str(parsed) != owner_id:
        raise ValueError("Invalid owner identifier format.")

    return owner_id


def validate_identity(identity_config):
    """Validate guest identity configuration."""

    if not isinstance(identity_config, dict):
        raise ValueError("Invalid identity configuration.")

    identity = {
        "hostname": validate_hostname(
            identity_config.get("hostname")
        ),
        "username": validate_username(
            identity_config.get("username")
        ),
        "ssh_public_key": validate_ssh_key(
            identity_config.get("ssh_public_key")
        )
    }

    password_hash = validate_desktop_password_hash(
        identity_config.get("desktop_password_hash")
    )

    if password_hash is not None:
        identity["desktop_password_hash"] = password_hash

    return identity


def get_provisioning_status():
    """Return current provisioning capabilities."""

    templates = list_templates()

    return {
        "total_templates": len(templates),
        "available_templates": len(
            list_templates(available_only=True)
        ),
        "unavailable_templates": len(
            list_templates(available_only=False)
        ) - len(list_templates(available_only=True)),
        "supported_provisioning_methods": sorted({
            template["provisioning_method"]
            for template in templates
        }),
        "production_ready": False
    }


def prepare_instance(
    vm_id,
    os_id,
    identity_config,
    trusted_context,
    *,
    development=False,
    credential_sink=None
):
    """
    Common provisioning entry point.

    Default mode preserves deployment validation.
    Explicit development mode prepares registered
    template artifacts through the trusted worker interface.

    Development mode must never be selected directly
    from untrusted browser input.
    """

    if type(development) is not bool:
        raise ValueError("Invalid provisioning mode.")

    if development:

        from provisioning.registered_provisioning import (
            prepare_registered_instance
        )

        return prepare_registered_instance(
            vm_id=vm_id,
            os_id=os_id,
            identity_config=identity_config,
            trusted_context=trusted_context,
            credential_sink=credential_sink
        )

    if credential_sink is not None:
        raise ValueError(
            "Credential handler requires development mode."
        )

    validate_vm_id(vm_id)

    owner_id = validate_trusted_context(
        trusted_context
    )

    template = get_template(os_id)

    resources = trusted_context.get("resources")

    if not isinstance(resources, dict):
        raise ValueError("Invalid resource configuration.")

    validation = validate_profile(
        os_id,
        resources
    )

    if not validation["valid"]:
        return {
            "vm_id": vm_id,
            "status": "rejected",
            "error_code": "INVALID_RESOURCES",
            "errors": validation["errors"]
        }

    if not is_available(os_id):
        return {
            "vm_id": vm_id,
            "status": "rejected",
            "error_code": "TEMPLATE_UNAVAILABLE"
        }

    if template["provisioning_method"] != "cloud_init":
        return {
            "vm_id": vm_id,
            "status": "rejected",
            "error_code": "PROVISIONING_NOT_IMPLEMENTED"
        }

    identity = validate_identity(identity_config)

    return {
        "vm_id": vm_id,
        "os_id": os_id,
        "owner_id": owner_id,
        "hostname": identity["hostname"],
        "provisioning_method": "cloud_init",
        "status": "validated",
        "approved_for_deployment": False
    }


def prepare_test_instance(
    vm_id,
    os_id,
    identity_config,
    trusted_context,
    expected_checksum
):
    """Prepare an independent development test instance."""

    validate_vm_id(vm_id)

    owner_id = validate_trusted_context(trusted_context)

    template = get_template(os_id)

    if not is_method_supported(os_id):
        raise ValueError("Unsupported provisioning method.")

    resources = trusted_context.get("resources")

    if not isinstance(resources, dict):
        raise ValueError("Invalid resource configuration.")

    validation = validate_profile(os_id, resources)

    if not validation["valid"]:
        raise ValueError("Invalid resource allocation.")

    identity = validate_identity(identity_config)

    password_hash = identity.get("desktop_password_hash")

    if (
        password_hash is not None
        and not supports_desktop_password(os_id)
    ):
        raise ValueError(
            "Desktop password provisioning is not supported "
            "for this provisioning method."
        )

    if (
        template["provisioning_method"] == "linux_firstboot"
        and identity["username"] == "templateadmin"
    ):
        raise ValueError("Reserved template account username.")

    disk = None
    seed = None

    try:
        disk = create_instance_disk(
            vm_id=vm_id,
            os_id=os_id,
            expected_checksum=expected_checksum,
            disk_gib=resources["disk_gib"]
        )

        seed = create_provisioning_seed(
            vm_id=vm_id,
            os_id=os_id,
            hostname=identity["hostname"],
            username=identity["username"],
            ssh_public_key=identity["ssh_public_key"],
            desktop_password_hash=password_hash
        )

        return {
            "vm_id": vm_id,
            "owner_id": owner_id,
            "os_id": os_id,
            "hostname": identity["hostname"],
            "resources": resources.copy(),
            "disk_path": disk["disk_path"],
            "seed_path": seed["seed_path"],
            "provisioning_method": template["provisioning_method"],
            "status": "prepared",
            "test_only": True,
            "approved_for_deployment": False
        }

    except Exception:

        if seed is not None:
            Path(seed["seed_path"]).unlink(missing_ok=True)

        if disk is not None:
            Path(disk["disk_path"]).unlink(missing_ok=True)

        raise

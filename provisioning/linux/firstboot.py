
from provisioning.catalog_manager import get_template

from provisioning.cloud_init.generator import (
    validate_hostname,
    validate_username,
    validate_ssh_key,
    validate_desktop_password_hash
)

from provisioning.template_manager import validate_vm_id


SUPPORTED_SYSTEMS = {
    "arch-linux",
    "linux-mint"
}


def generate_firstboot_config(
    vm_id,
    os_id,
    hostname,
    username,
    ssh_public_key,
    *,
    desktop_password_hash=None
):
    validate_vm_id(vm_id)

    template = get_template(os_id)

    if os_id not in SUPPORTED_SYSTEMS:
        raise ValueError("Unsupported Linux operating system.")

    if template["provisioning_method"] != "linux_firstboot":
        raise ValueError("Invalid provisioning method.")

    hostname = validate_hostname(hostname)
    username = validate_username(username)
    public_key = validate_ssh_key(ssh_public_key)

    password_hash = validate_desktop_password_hash(
        desktop_password_hash
    )

    if password_hash is not None and os_id != "linux-mint":
        raise ValueError(
            "Desktop password provisioning is not supported "
            "for this operating system."
        )

    config = {
        "schema_version": 1,
        "vm_id": vm_id,
        "os_id": os_id,
        "hostname": hostname,
        "username": username,
        "ssh_public_key": public_key,
        "security": {
            "disable_root_login": True,
            "disable_password_authentication": True,
            "regenerate_ssh_host_keys": True,
            "regenerate_machine_id": True,
            "lock_default_accounts": True
        },
        "network": {
            "method": "dhcp"
        },
        "status": "configuration_prepared",
        "approved_for_deployment": False
    }

    if password_hash is not None:
        config["desktop_password_hash"] = password_hash

    return config

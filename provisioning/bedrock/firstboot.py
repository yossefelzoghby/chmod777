
from provisioning.catalog_manager import get_template

from provisioning.template_manager import validate_vm_id

from provisioning.cloud_init.generator import (
    validate_hostname,
    validate_username,
    validate_ssh_key,
    validate_desktop_password_hash
)


def generate_bedrock_config(
    vm_id,
    hostname,
    username,
    ssh_public_key,
    *,
    desktop_password_hash=None
):

    validate_vm_id(vm_id)

    template = get_template("bedrock-linux")

    if template["provisioning_method"] != "bedrock_firstboot":
        raise ValueError("Invalid provisioning method.")

    hostname = validate_hostname(hostname)
    username = validate_username(username)
    public_key = validate_ssh_key(ssh_public_key)

    config = {
        "schema_version": 1,
        "vm_id": vm_id,
        "os_id": "bedrock-linux",
        "hostname": hostname,
        "username": username,
        "ssh_public_key": public_key,
        "bedrock": {
            "conversion_required": False,
            "verify_conversion": True,
            "base_distribution": "debian",
            "init_system": "systemd"
        },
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

    password_hash = validate_desktop_password_hash(desktop_password_hash)
    if password_hash is not None:
        config["desktop_password_hash"] = password_hash
    return config

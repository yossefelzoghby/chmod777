from provisioning.catalog_manager import get_template

from provisioning.template_manager import validate_vm_id

from provisioning.cloud_init.generator import (
    validate_hostname,
    validate_username,
    validate_ssh_key,
    validate_desktop_password_hash
)


def generate_freebsd_config(
    vm_id,
    hostname,
    username,
    ssh_public_key,
    *,
    desktop_password_hash=None
):
    validate_vm_id(vm_id)

    template = get_template("freebsd")

    if template["provisioning_method"] != "freebsd_firstboot":
        raise ValueError("Invalid provisioning method.")

    hostname = validate_hostname(hostname)
    username = validate_username(username)

    if username in {
        "root", "admin", "administrator",
        "daemon", "bin", "sys", "nobody", "toor",
        "templateadmin", "operator", "wheel"
    }:
        raise ValueError("Reserved FreeBSD username.")
    public_key = validate_ssh_key(ssh_public_key)

    config = {
        "schema_version": 1,
        "vm_id": vm_id,
        "os_id": "freebsd",
        "hostname": hostname,
        "username": username,
        "ssh_public_key": public_key,
        "security": {
            "disable_root_login": True,
            "disable_password_authentication": True,
            "regenerate_ssh_host_keys": True,
            "regenerate_host_identity": True,
            "lock_default_accounts": True
        },
        "network": {
            "method": "dhcp",
            "interface": "vtnet0"
        },
        "services": {
            "sshd": True
        },
        "status": "configuration_prepared",
        "approved_for_deployment": False
    }

    password_hash = validate_desktop_password_hash(desktop_password_hash)
    if password_hash is not None:
        config["desktop_password_hash"] = password_hash
    return config


from provisioning.catalog_manager import get_template

from provisioning.cloud_init.generator import (
    create_seed_iso,
    validate_desktop_password_hash
)

from provisioning.linux.seed import create_firstboot_seed

from provisioning.freebsd.seed import create_freebsd_seed

from provisioning.bedrock.seed import create_bedrock_seed


SUPPORTED_METHODS = {
    "cloud_init",
    "linux_firstboot",
    "freebsd_firstboot",
    "bedrock_firstboot"
}


def supports_desktop_password(os_id):
    template = get_template(os_id)

    method = template["provisioning_method"]

    return (
        method == "cloud_init"
        or (
            method == "linux_firstboot"
            and os_id == "linux-mint"
        )
    )


def create_provisioning_seed(
    vm_id,
    os_id,
    hostname,
    username,
    ssh_public_key,
    *,
    desktop_password_hash=None
):
    template = get_template(os_id)

    method = template["provisioning_method"]

    password_hash = validate_desktop_password_hash(
        desktop_password_hash
    )

    if (
        password_hash is not None
        and not supports_desktop_password(os_id)
    ):
        raise ValueError(
            "Desktop password provisioning is not supported "
            "for this provisioning method."
        )

    if method == "cloud_init":

        result = create_seed_iso(
            vm_id=vm_id,
            hostname=hostname,
            username=username,
            ssh_public_key=ssh_public_key,
            desktop_password_hash=password_hash
        )

    elif method == "linux_firstboot":

        result = create_firstboot_seed(
            vm_id=vm_id,
            os_id=os_id,
            hostname=hostname,
            username=username,
            ssh_public_key=ssh_public_key,
            desktop_password_hash=password_hash
        )

    elif method == "freebsd_firstboot":

        result = create_freebsd_seed(
            vm_id=vm_id,
            os_id=os_id,
            hostname=hostname,
            username=username,
            ssh_public_key=ssh_public_key
        )

    elif method == "bedrock_firstboot":

        result = create_bedrock_seed(
            vm_id=vm_id,
            os_id=os_id,
            hostname=hostname,
            username=username,
            ssh_public_key=ssh_public_key
        )

    else:

        raise ValueError(
            f"Unsupported provisioning method: {method}"
        )

    return {
        **result,
        "vm_id": vm_id,
        "os_id": os_id,
        "provisioning_method": method,
        "approved_for_deployment": False
    }


def is_method_supported(os_id):

    template = get_template(os_id)

    return (
        template["provisioning_method"]
        in SUPPORTED_METHODS
    )

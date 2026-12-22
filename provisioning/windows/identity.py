
import re
import secrets
import string

from provisioning.catalog_manager import get_template
from provisioning.template_manager import validate_vm_id


SUPPORTED_SYSTEMS = {
    "windows-10",
    "windows-11",
    "windows-server-2022-desktop",
    "windows-server-2022-core"
}


def validate_computer_name(name):
    if not isinstance(name, str):
        raise ValueError("Invalid computer name.")

    if not re.fullmatch(
        r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,13}[A-Za-z0-9])?",
        name
    ):
        raise ValueError("Invalid Windows computer name.")

    if name.isdigit():
        raise ValueError("Computer name cannot contain only digits.")

    return name.upper()


def validate_windows_username(username):
    if not isinstance(username, str):
        raise ValueError("Invalid Windows username.")

    if not re.fullmatch(
        r"[A-Za-z][A-Za-z0-9_-]{0,19}",
        username
    ):
        raise ValueError("Invalid Windows username.")

    reserved = {
        "administrator",
        "admin",
        "guest",
        "defaultaccount",
        "wdagutilityaccount",
        "system",
        "root"
    }

    if username.lower() in reserved:
        raise ValueError("Reserved Windows username.")

    return username


def generate_secure_password(length=24):
    if type(length) is not int or not 16 <= length <= 128:
        raise ValueError("Invalid password length.")

    groups = [
        string.ascii_uppercase,
        string.ascii_lowercase,
        string.digits,
        "!@#$%_-+="
    ]

    alphabet = "".join(groups)

    password = [secrets.choice(group) for group in groups]

    password.extend(
        secrets.choice(alphabet)
        for _ in range(length - len(password))
    )

    secrets.SystemRandom().shuffle(password)

    return "".join(password)


def generate_windows_identity(
    vm_id,
    os_id,
    computer_name,
    username
):
    validate_vm_id(vm_id)

    if os_id not in SUPPORTED_SYSTEMS:
        raise ValueError("Unsupported Windows operating system.")

    template = get_template(os_id)

    if template["provisioning_method"] != "windows_sysprep":
        raise ValueError("Invalid provisioning method.")

    computer_name = validate_computer_name(computer_name)
    username = validate_windows_username(username)

    return {
        "schema_version": 1,
        "vm_id": vm_id,
        "os_id": os_id,
        "computer_name": computer_name,
        "username": username,
        "firmware": template["firmware"],
        "tpm": template["tpm"],
        "tpm_version": template.get("tpm_version"),
        "secure_boot": template["secure_boot"],
        "security": {
            "unique_credentials_required": True,
            "automatic_login": False,
            "disable_guest_account": True,
            "generalize_system": True,
            "independent_nvram": True,
            "independent_tpm": template["tpm"]
        },
        "status": "identity_prepared",
        "approved_for_deployment": False
    }

import re
from dataclasses import dataclass, field
from uuid import UUID


class VMError(Exception):
    def __init__(self, code, message):
        self.code = code
        self.message = message
        super().__init__(message)


@dataclass(frozen=True)
class TrustedContext:
    actor_id: str
    active: bool = True
    permissions: frozenset = field(default_factory=frozenset)
    audit_reason: str = ""


def validate_uuid(value):
    try:
        return str(UUID(str(value)))
    except (ValueError, TypeError, AttributeError):
        raise VMError("INVALID_ID", "Invalid UUID.") from None


def validate_integer(value, minimum, maximum, name):
    if type(value) is not int:
        raise VMError("INVALID_CONFIG", f"{name} must be an integer.")

    if not minimum <= value <= maximum:
        raise VMError("INVALID_CONFIG", f"Invalid {name}.")

    return value


def validate_name(value):
    if not isinstance(value, str):
        raise VMError("INVALID_NAME", "Invalid VM name.")

    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 _-]{0,63}", value):
        raise VMError("INVALID_NAME", "Invalid VM name.")

    return value


def require_active(context):
    if not isinstance(context, TrustedContext):
        raise VMError("FORBIDDEN", "Trusted context is required.")

    if not context.active:
        raise VMError("ACCOUNT_DISABLED", "Account is inactive.")

    return validate_uuid(context.actor_id)


def authorize(vm, context):
    actor = require_active(context)

    if vm["owner_id"] == actor:
        return

    if (
        "resource.manage_all" in context.permissions
        and context.audit_reason.strip()
    ):
        return

    raise VMError("FORBIDDEN", "Resource access denied.")


def validate_config(config):
    if not isinstance(config, dict):
        raise VMError("INVALID_CONFIG", "Configuration must be an object.")

    allowed = {
        "vm_id",
        "name",
        "os_id",
        "vcpu",
        "ram_mib",
        "disk_gib",
        "network_id",
        "start",
        "ssh",
        "vnc",
    }

    if set(config) - allowed:
        raise VMError("INVALID_CONFIG", "Unsupported configuration fields.")

    required = {
        "name",
        "os_id",
        "vcpu",
        "ram_mib",
        "disk_gib",
        "network_id",
    }

    if not required.issubset(config):
        raise VMError("INVALID_CONFIG", "Missing required fields.")

    result = dict(config)

    result["name"] = validate_name(config["name"])
    result["network_id"] = validate_uuid(config["network_id"])

    if "vm_id" in config:
        result["vm_id"] = validate_uuid(config["vm_id"])

    os_id = config["os_id"]

    if not isinstance(os_id, str) or not re.fullmatch(
        r"[a-z0-9-]{1,40}", os_id
    ):
        raise VMError("INVALID_OS", "Invalid OS identifier.")

    result["vcpu"] = validate_integer(
        config["vcpu"], 1, 64, "vCPU"
    )

    result["ram_mib"] = validate_integer(
        config["ram_mib"], 512, 262144, "RAM"
    )

    result["disk_gib"] = validate_integer(
        config["disk_gib"], 5, 2048, "disk"
    )

    for key, default in [
        ("start", False),
        ("ssh", True),
        ("vnc", True),
    ]:
        value = config.get(key, default)

        if type(value) is not bool:
            raise VMError("INVALID_CONFIG", f"Invalid {key} value.")

        result[key] = value

    return result
"""Local guest password provisioning, separate from portal authentication."""
import subprocess

from provisioning.cloud_init.generator import validate_desktop_password_hash
from provisioning.seed_manager import supports_desktop_password
from integration.offline_guest_password import available as offline_available


def password_mode(os_id: str, *, freebsd_ready=False) -> str:
    if os_id == "freebsd":
        return "automatic" if freebsd_ready else "unsupported"
    if os_id in {"arch-linux","bedrock-linux","windows-11"}:
        return "automatic" if offline_available() else "unsupported"
    return "automatic" if supports_desktop_password(os_id) else "unsupported"


def hash_guest_password(password: str) -> str:
    """Generate a fresh SHA-512 crypt salt; pass secrets only on stdin."""
    if not isinstance(password, str) or len(password) < 12:
        raise ValueError("Guest password must contain at least 12 characters.")
    try:
        encoded = password.encode("utf-8")
    except UnicodeError:
        raise ValueError("Invalid password encoding.") from None
    if len(encoded) > 128 or any(ord(c) < 32 or 127 <= ord(c) <= 159 for c in password):
        raise ValueError("Guest password contains invalid characters or is too long.")
    try:
        result = subprocess.run(
            ["openssl", "passwd", "-6", "-stdin"],
            input=encoded + b"\n", capture_output=True, check=True, timeout=10,
        )
        return validate_desktop_password_hash(result.stdout.decode("ascii").strip())
    except (OSError, subprocess.SubprocessError, UnicodeError, ValueError):
        raise RuntimeError("Guest password hashing unavailable.") from None

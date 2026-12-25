
import json
import os
import re
import subprocess
import tempfile

from pathlib import Path

from provisioning.image_manager import (
    STORAGE_ROOT,
    initialize_storage
)

from provisioning.template_manager import validate_vm_id


CLOUD_INIT_DIR = STORAGE_ROOT / "cloud_init"


def validate_hostname(hostname):
    if not isinstance(hostname, str):
        raise ValueError("Invalid hostname.")

    pattern = r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?"

    if not re.fullmatch(pattern, hostname):
        raise ValueError("Invalid hostname.")

    return hostname.lower()


def validate_username(username):
    if not isinstance(username, str):
        raise ValueError("Invalid username.")

    if not re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", username):
        raise ValueError("Invalid username.")

    if username in {
        "root", "daemon", "bin", "sys",
        "nobody", "admin", "administrator"
    }:
        raise ValueError("Reserved username.")

    return username


def validate_ssh_key(public_key):
    if not isinstance(public_key, str):
        raise ValueError("Invalid SSH public key.")

    if len(public_key) > 16384:
        raise ValueError("SSH public key is too large.")

    if any(ord(char) < 32 or ord(char) == 127
           for char in public_key):
        raise ValueError("Invalid SSH key characters.")

    parts = public_key.strip().split()

    if len(parts) < 2:
        raise ValueError("Invalid SSH public key.")

    if parts[0] not in {
        "ssh-ed25519",
        "ssh-rsa",
        "ecdsa-sha2-nistp256",
        "ecdsa-sha2-nistp384",
        "ecdsa-sha2-nistp521"
    }:
        raise ValueError("Unsupported SSH key type.")

    normalized = " ".join(parts[:2])

    result = subprocess.run(
        ["ssh-keygen", "-l", "-f", "/dev/stdin"],
        input=normalized + "\n",
        capture_output=True,
        text=True,
        timeout=10
    )

    if result.returncode != 0:
        raise ValueError("Invalid SSH public key.")

    return normalized


def initialize_cloud_init_storage():
    initialize_storage()

    if CLOUD_INIT_DIR.is_symlink():
        raise ValueError("Symbolic links are not allowed.")

    CLOUD_INIT_DIR.mkdir(mode=0o700, exist_ok=True)
    CLOUD_INIT_DIR.chmod(0o700)

    return CLOUD_INIT_DIR


def validate_desktop_password_hash(password_hash):
    if password_hash is None:
        return None

    if not isinstance(password_hash, str):
        raise ValueError("Invalid desktop password hash.")

    pattern = r"\$6\$[./A-Za-z0-9]{1,16}\$[./A-Za-z0-9]{86}"

    if not re.fullmatch(pattern, password_hash):
        raise ValueError("Invalid desktop password hash.")

    return password_hash


def generate_cloud_init(
    vm_id,
    hostname,
    username,
    ssh_public_key,
    *,
    desktop_password_hash=None
):
    validate_vm_id(vm_id)

    hostname = validate_hostname(hostname)
    username = validate_username(username)
    public_key = validate_ssh_key(ssh_public_key)

    desktop_password_hash = validate_desktop_password_hash(
        desktop_password_hash
    )

    user_data = {
        "hostname": hostname,
        "manage_etc_hosts": True,
        "disable_root": True,
        "ssh_pwauth": False,
        "ssh_deletekeys": True,
        "ssh_genkeytypes": ["rsa", "ecdsa", "ed25519"],
        "users": [
            {
                "name": username,
                "shell": "/bin/bash",
                "lock_passwd": True,
                "ssh_authorized_keys": [public_key]
            }
        ],
        "growpart": {
            "mode": "auto",
            "devices": ["/"]
        },
        "resize_rootfs": True
    }

    if desktop_password_hash is not None:
        user_data["users"][0]["lock_passwd"] = False
        user_data["users"][0]["hashed_passwd"] = (
            desktop_password_hash
        )

    meta_data = {
        "instance-id": vm_id,
        "local-hostname": hostname
    }

    return {
        "user_data": (
            "#cloud-config\n"
            + json.dumps(user_data, indent=2)
            + "\n"
        ),
        "meta_data": json.dumps(meta_data, indent=2)
    }


def create_seed_iso(
    vm_id,
    hostname,
    username,
    ssh_public_key,
    *,
    desktop_password_hash=None
):
    config = generate_cloud_init(
        vm_id,
        hostname,
        username,
        ssh_public_key,
        desktop_password_hash=desktop_password_hash
    )

    initialize_cloud_init_storage()

    destination = CLOUD_INIT_DIR / f"{vm_id}-seed.iso"

    if destination.exists() or destination.is_symlink():
        raise FileExistsError("Seed ISO already exists.")

    with tempfile.TemporaryDirectory(
        dir=CLOUD_INIT_DIR
    ) as directory:

        root = Path(directory)

        user_data = root / "user-data"
        meta_data = root / "meta-data"
        seed_iso = root / "seed.iso"

        user_data.write_text(
            config["user_data"],
            encoding="utf-8"
        )

        meta_data.write_text(
            config["meta_data"],
            encoding="utf-8"
        )

        user_data.chmod(0o600)
        meta_data.chmod(0o600)

        subprocess.run(
            [
                "cloud-localds",
                str(seed_iso),
                str(user_data),
                str(meta_data)
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=60
        )

        seed_iso.chmod(0o600)

        os.link(seed_iso, destination)

    return {
        "vm_id": vm_id,
        "hostname": validate_hostname(hostname),
        "seed_path": str(destination),
        "provisioning_method": "cloud_init",
        "status": "prepared"
    }

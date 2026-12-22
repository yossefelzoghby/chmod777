import time

import json
import os
import pwd
import re
import subprocess
import uuid

from pathlib import Path


CONFIG_PATH = Path("/run/chmod777-seed/firstboot.json")
STATE_DIR = Path("/var/lib/chmod777")
COMPLETED_FILE = STATE_DIR / "firstboot-completed"


def run_command(*arguments, timeout=60):
    return subprocess.run(
        arguments,
        check=True,
        capture_output=True,
        text=True,
        timeout=timeout
    )


def validate_desktop_password_hash(password_hash):
    if password_hash is None:
        return None

    if not isinstance(password_hash, str):
        raise ValueError("Invalid desktop password hash.")

    pattern = r"\$6\$[./A-Za-z0-9]{1,16}\$[./A-Za-z0-9]{86}"

    if not re.fullmatch(pattern, password_hash):
        raise ValueError("Invalid desktop password hash.")

    return password_hash


def validate_config(config):
    if not isinstance(config, dict):
        raise ValueError("Invalid firstboot configuration.")

    if type(config.get("schema_version")) is not int or config.get("schema_version") != 1:
        raise ValueError("Unsupported configuration version.")

    os_id = config.get("os_id")

    if os_id not in {"arch-linux", "linux-mint", "bedrock-linux"}:
        raise ValueError("Unsupported operating system.")

    if os_id == "bedrock-linux":
        bedrock = config.get("bedrock")
        if not isinstance(bedrock, dict):
            raise ValueError("Missing Bedrock configuration.")

        if (
            bedrock.get("conversion_required") is not False
            or bedrock.get("verify_conversion") is not True
            or bedrock.get("base_distribution") != "debian"
            or bedrock.get("init_system") != "systemd"
        ):
            raise ValueError("Invalid Bedrock configuration.")

        security = config.get("security")
        if not isinstance(security, dict):
            raise ValueError("Missing security configuration.")

        for setting in (
            "disable_root_login",
            "disable_password_authentication",
            "regenerate_ssh_host_keys",
            "regenerate_machine_id",
            "lock_default_accounts"
        ):
            if security.get(setting) is not True:
                raise ValueError("Unsafe Bedrock security configuration.")

        if config.get("network") != {"method": "dhcp"}:
            raise ValueError("Unsupported Bedrock network configuration.")

    vm_id = config.get("vm_id")

    if not isinstance(vm_id, str):
        raise ValueError("Invalid VM identifier.")

    if str(uuid.UUID(vm_id)) != vm_id:
        raise ValueError("Invalid VM identifier format.")

    hostname = config.get("hostname", "")
    username = config.get("username", "")
    public_key = config.get("ssh_public_key", "")

    if not isinstance(hostname, str) or not re.fullmatch(
        r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?",
        hostname
    ):
        raise ValueError("Invalid hostname.")

    if not isinstance(username, str) or not re.fullmatch(
        r"[a-z_][a-z0-9_-]{0,31}", username
    ):
        raise ValueError("Invalid username.")

    if username in {
        "root", "admin", "administrator",
        "daemon", "bin", "sys", "nobody",
        "templateadmin"
    }:
        raise ValueError("Reserved username.")

    if not isinstance(public_key, str):
        raise ValueError("Invalid SSH public key.")

    if len(public_key) > 16384 or any(
        ord(char) < 32 or ord(char) == 127
        for char in public_key
    ):
        raise ValueError("Invalid SSH key characters.")

    parts = public_key.split()

    if len(parts) < 2 or parts[0] not in {
        "ssh-ed25519",
        "ssh-rsa",
        "ecdsa-sha2-nistp256",
        "ecdsa-sha2-nistp384",
        "ecdsa-sha2-nistp521"
    }:
        raise ValueError("Invalid SSH public key.")

    public_key = " ".join(parts[:2])

    result = subprocess.run(
        ["ssh-keygen", "-l", "-f", "/dev/stdin"],
        input=public_key + "\n",
        capture_output=True,
        text=True,
        timeout=10
    )

    if result.returncode != 0:
        raise ValueError("Invalid SSH public key.")

    password_hash = validate_desktop_password_hash(
        config.get("desktop_password_hash")
    )

    if password_hash is not None and os_id != "linux-mint":
        raise ValueError(
            "Desktop password provisioning is not supported "
            "for this operating system."
        )

    return (
        hostname.lower(),
        username,
        public_key,
        password_hash
    )


def configure_hostname(hostname):
    run_command(
        "hostnamectl",
        "set-hostname",
        hostname
    )


def configure_user(
    username,
    public_key,
    desktop_password_hash=None
):
    try:
        pwd.getpwnam(username)
    except KeyError:
        pass
    else:
        raise ValueError("Guest account already exists.")

    password_hash = validate_desktop_password_hash(
        desktop_password_hash
    )

    run_command(
        "useradd",
        "--create-home",
        "--shell",
        "/bin/bash",
        username
    )

    run_command("passwd", "-l", username)

    account = pwd.getpwnam(username)

    home = Path(account.pw_dir)
    home.chmod(0o700)

    ssh_directory = home / ".ssh"

    ssh_directory.mkdir(
        mode=0o700,
        exist_ok=False
    )

    authorized_keys = ssh_directory / "authorized_keys"

    with authorized_keys.open("x", encoding="utf-8") as file:
        file.write(public_key + "\n")

    authorized_keys.chmod(0o600)

    os.chown(
        ssh_directory,
        account.pw_uid,
        account.pw_gid
    )

    os.chown(
        authorized_keys,
        account.pw_uid,
        account.pw_gid
    )

    if password_hash is not None:
        result = subprocess.run(
            ["chpasswd", "-e"],
            input=f"{username}:{password_hash}\n",
            capture_output=True,
            text=True,
            timeout=30
        )

        if result.returncode != 0:
            raise RuntimeError(
                "Desktop password configuration failed."
            )

        status = run_command(
            "passwd", "-S", username
        ).stdout.split()

        if len(status) < 2 or status[1] != "P":
            raise RuntimeError(
                "Desktop password activation failed."
            )

        print("Desktop password configured successfully.")


def configure_ssh_security():
    directory = Path("/etc/ssh/sshd_config.d")
    directory.mkdir(mode=0o755, exist_ok=True)

    config = directory / "00-chmod777-security.conf"

    config.write_text(
        "UsePAM yes\n"
        "PermitRootLogin no\n"
        "PasswordAuthentication no\n"
        "KbdInteractiveAuthentication no\n"
        "PermitEmptyPasswords no\n"
        "PubkeyAuthentication yes\n"
        "AuthorizedKeysFile .ssh/authorized_keys\n"
        "AuthorizedKeysCommand none\n"
        "AuthenticationMethods publickey\n",
        encoding="utf-8"
    )

    config.chmod(0o644)

    for key in Path("/etc/ssh").glob("ssh_host_*"):
        if key.is_file():
            key.unlink()

    run_command("ssh-keygen", "-A")

    Path("/run/sshd").mkdir(
        mode=0o755,
        exist_ok=True
    )

    run_command("/usr/sbin/sshd", "-t")

    effective = run_command(
        "/usr/sbin/sshd", "-T"
    ).stdout

    required = [
        "usepam yes",
        "permitrootlogin no",
        "passwordauthentication no",
        "kbdinteractiveauthentication no",
        "permitemptypasswords no",
        "pubkeyauthentication yes",
        "authorizedkeysfile .ssh/authorized_keys",
        "authorizedkeyscommand none",
        "authenticationmethods publickey"
    ]

    settings = set()

    for line in effective.splitlines():
        parts = line.split(maxsplit=1)

        if len(parts) == 2:
            settings.add(
                f"{parts[0].lower()} {parts[1]}"
            )

    if not all(item in settings for item in required):
        raise RuntimeError(
            "SSH security validation failed."
        )


def configure_arch_package_keyring():
    keyring = Path("/etc/pacman.d/gnupg")

    if keyring.exists() or keyring.is_symlink():
        raise RuntimeError(
            "Arch package keyring was not generalized."
        )

    run_command("pacman-key", "--init", timeout=120)

    run_command(
        "pacman-key", "--populate", "archlinux",
        timeout=120
    )

    print("Arch package keyring initialized.")


def verify_bedrock_guest():
    version = run_command("/bedrock/bin/brl", "version").stdout.strip()

    if not version.startswith("Bedrock Linux 0.7."):
        raise RuntimeError("Bedrock conversion verification failed.")

    required = {"bedrock: enabled", "debian: enabled"}
    deadline = time.monotonic() + 60

    while True:
        status = {
            line.strip()
            for line in run_command(
                "/bedrock/bin/brl", "status", timeout=5
            ).stdout.splitlines()
        }

        if required.issubset(status):
            break

        if time.monotonic() >= deadline:
            raise RuntimeError(
                f"Required Bedrock strata are not enabled. "
                f"Observed status: {sorted(status)}"
            )

        time.sleep(2)

    init = run_command("ps", "-p", "1", "-o", "comm=").stdout.strip()

    if init != "systemd":
        raise RuntimeError("Unsupported Bedrock init system.")

    machine_id = Path("/etc/machine-id").read_text().strip()

    if not re.fullmatch(r"[0-9a-f]{32}", machine_id):
        raise RuntimeError("Invalid machine identity.")

    print("Bedrock guest verification completed.")


def apply_firstboot():
    if os.geteuid() != 0:
        raise PermissionError("Root privileges required.")

    if COMPLETED_FILE.exists():
        raise RuntimeError("First-boot already completed.")

    with CONFIG_PATH.open("r", encoding="utf-8") as file:
        config = json.load(file)

    (
        hostname,
        username,
        public_key,
        password_hash
    ) = validate_config(config)

    os_release = {}

    for line in Path("/etc/os-release").read_text().splitlines():
        key, separator, value = line.partition("=")

        if separator:
            os_release[key] = value.strip('"')

    expected_os = {
        "linux-mint": "linuxmint",
        "arch-linux": "arch",
        "bedrock-linux": "debian"
    }

    if os_release.get("ID") != expected_os[config["os_id"]]:
        raise RuntimeError(
            "Provisioning configuration does not match guest OS."
        )

    if config["os_id"] == "arch-linux":
        configure_arch_package_keyring()

    if config["os_id"] == "bedrock-linux":
        verify_bedrock_guest()

    configure_ssh_security()

    configure_hostname(hostname)

    configure_user(
        username,
        public_key,
        desktop_password_hash=password_hash
    )

    STATE_DIR.mkdir(
        mode=0o700,
        exist_ok=True
    )

    STATE_DIR.chmod(0o700)

    with COMPLETED_FILE.open("x", encoding="utf-8") as file:
        file.write(config["vm_id"])

    COMPLETED_FILE.chmod(0o600)

    print("First-boot configuration completed.")


if __name__ == "__main__":
    apply_firstboot()

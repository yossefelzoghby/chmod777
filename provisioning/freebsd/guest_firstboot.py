
import json
import os
import pwd
import re
import uuid
import subprocess

from pathlib import Path


CONFIG_PATH = Path("/mnt/chmod777-seed/firstboot.json")
STATE_DIR = Path("/var/db/chmod777")
COMPLETED_FILE = STATE_DIR / "firstboot-completed"


def run_command(*arguments):
    return subprocess.run(
        arguments,
        capture_output=True,
        text=True,
        check=True,
        timeout=60
    )


def validate_config(config):
    if config.get("schema_version") != 1:
        raise ValueError("Invalid configuration version.")

    if config.get("os_id") != "freebsd":
        raise ValueError("Invalid operating system.")

    vm_id = config.get("vm_id", "")

    if str(uuid.UUID(vm_id)) != vm_id:
        raise ValueError("Invalid VM identifier.")

    hostname = config.get("hostname", "")
    username = config.get("username", "")
    public_key = config.get("ssh_public_key", "")

    if not re.fullmatch(
        r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?",
        hostname
    ):
        raise ValueError("Invalid hostname.")

    if not re.fullmatch(
        r"[a-z_][a-z0-9_-]{0,31}", username
    ):
        raise ValueError("Invalid username.")

    if username in {
        "root", "admin", "administrator",
        "daemon", "bin", "sys", "nobody", "toor"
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

    return hostname.lower(), username, public_key


def configure_hostname(hostname):
    run_command("sysrc", f"hostname={hostname}")
    run_command("hostname", hostname)


def configure_user(username, public_key):
    try:
        pwd.getpwnam(username)
    except KeyError:
        pass
    else:
        raise ValueError("Guest account already exists.")

    run_command(
        "pw", "useradd",
        "-n", username,
        "-m",
        "-s", "/bin/sh",
        "-w", "no"
    )

    account = pwd.getpwnam(username)

    ssh_directory = Path(account.pw_dir) / ".ssh"

    ssh_directory.mkdir(mode=0o700, exist_ok=False)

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


def configure_ssh_security():
    config = Path("/etc/ssh/sshd_config")

    config.write_text(
        "PermitRootLogin no\n"
        "PasswordAuthentication no\n"
        "KbdInteractiveAuthentication no\n"
        "PermitEmptyPasswords no\n"
        "PubkeyAuthentication yes\n"
        "AuthorizedKeysFile .ssh/authorized_keys\n"
        "UsePAM yes\n"
        "Subsystem sftp internal-sftp\n",
        encoding="utf-8"
    )

    config.chmod(0o600)

    for key in Path("/etc/ssh").glob("ssh_host_*"):
        if key.is_file():
            key.unlink()

    run_command("ssh-keygen", "-A")

    run_command("/usr/sbin/sshd", "-t")

    effective = run_command("/usr/sbin/sshd", "-T").stdout

    required = [
        "permitrootlogin no",
        "passwordauthentication no",
        "kbdinteractiveauthentication no",
        "pubkeyauthentication yes"
    ]

    if not all(
        setting in effective.splitlines()
        for setting in required
    ):
        raise RuntimeError("SSH security validation failed.")


def configure_network():
    run_command(
        "sysrc",
        "ifconfig_vtnet0=DHCP"
    )


def apply_firstboot():
    if os.geteuid() != 0:
        raise PermissionError("Root privileges required.")

    if os.uname().sysname != "FreeBSD":
        raise RuntimeError("FreeBSD guest required.")

    if COMPLETED_FILE.exists():
        raise RuntimeError("First-boot already completed.")

    with CONFIG_PATH.open("r", encoding="utf-8") as file:
        config = json.load(file)

    hostname, username, public_key = validate_config(config)

    configure_ssh_security()
    configure_hostname(hostname)
    configure_user(username, public_key)
    configure_network()

    STATE_DIR.mkdir(mode=0o700, exist_ok=True)

    COMPLETED_FILE.write_text(
        config["vm_id"],
        encoding="utf-8"
    )

    COMPLETED_FILE.chmod(0o600)

    print("FreeBSD first-boot configuration completed.")


if __name__ == "__main__":
    apply_firstboot()

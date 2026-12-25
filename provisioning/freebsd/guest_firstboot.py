import json
import os
import pwd
import grp
import re
import uuid
import subprocess

from pathlib import Path


CONFIG_PATH = Path("/mnt/chmod777-seed/firstboot.json")
STATE_DIR = Path("/var/db/chmod777")
COMPLETED_FILE = STATE_DIR / "firstboot-completed"
PREPARED_FILE = STATE_DIR / "firstboot-prepared"


def run_command(*arguments):
    return subprocess.run(
        arguments,
        capture_output=True,
        text=True,
        check=True,
        timeout=60
    )


def validate_desktop_password_hash(value):
    if value is None:
        return None
    if not isinstance(value, str) or not re.fullmatch(r"\$6\$[./A-Za-z0-9]{1,16}\$[./A-Za-z0-9]{86}", value):
        raise ValueError("Invalid desktop password hash.")
    return value


def validate_config(config):
    if not isinstance(config, dict):
        raise ValueError("Invalid configuration.")

    if type(config.get("schema_version")) is not int or config["schema_version"] != 1:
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
        "daemon", "bin", "sys", "nobody", "toor",
        "templateadmin", "operator", "wheel"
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

    validate_desktop_password_hash(config.get("desktop_password_hash"))
    return hostname.lower(), username, public_key


def configure_hostname(hostname):
    run_command("sysrc", f"hostname={hostname}")
    run_command("hostname", hostname)


def configure_user(username, public_key, desktop_password_hash=None):
    password_hash = validate_desktop_password_hash(desktop_password_hash)
    try:
        pwd.getpwnam(username)
    except KeyError:
        pass
    else:
        raise ValueError("Guest account already exists.")

    home_root = Path("/home")

    if home_root.is_symlink():
        raise RuntimeError("Unexpected home root symlink.")

    home_root.mkdir(mode=0o755, exist_ok=True)

    if not home_root.is_dir() or home_root.stat().st_uid != 0:
        raise RuntimeError("Invalid home root.")

    home_root.chmod(0o711)

    run_command(
        "pw", "useradd",
        "-n", username,
        "-m",
        "-s", "/bin/sh",
        "-w", "no"
    )

    if password_hash is not None:
        result = subprocess.run(
            ["pw", "usermod", "-n", username, "-H", "0"],
            input=password_hash + "\n", capture_output=True, text=True, timeout=30
        )
        if result.returncode != 0:
            raise RuntimeError("Guest password configuration failed.")
        records = [line.split(":", 2) for line in Path("/etc/master.passwd").read_text().splitlines()]
        matches = [fields[1] for fields in records if len(fields) >= 2 and fields[0] == username]
        if matches != [password_hash]:
            raise RuntimeError("Guest password activation verification failed.")
    account = pwd.getpwnam(username)

    groups = {
        grp.getgrgid(gid).gr_name
        for gid in os.getgrouplist(username, account.pw_gid)
    }

    if account.pw_uid == 0 or groups.intersection(
        {"wheel", "operator", "root", "sudo", "admin"}
    ):
        raise RuntimeError("Unexpected privileged account.")

    home = Path(account.pw_dir)

    if not home.is_dir() or home.is_symlink():
        raise RuntimeError("Invalid home directory.")

    ownership = home.stat()

    if (ownership.st_uid, ownership.st_gid) != (
        account.pw_uid, account.pw_gid
    ):
        raise RuntimeError("Invalid home ownership.")

    home.chmod(0o700)

    ssh_directory = home / ".ssh"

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
        "AuthenticationMethods publickey\n"
        "AuthorizedKeysCommand none\n"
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
        "pubkeyauthentication yes",
        "permitemptypasswords no",
        "authenticationmethods publickey",
        "authorizedkeyscommand none",
        "authorizedkeysfile .ssh/authorized_keys",
        "usepam yes"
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

    os.umask(0o077)

    if COMPLETED_FILE.exists() or PREPARED_FILE.exists():
        raise RuntimeError("Existing first-boot state.")

    with CONFIG_PATH.open("r", encoding="utf-8") as file:
        config = json.load(file)

    hostname, username, public_key = validate_config(config)

    configure_ssh_security()
    configure_hostname(hostname)
    configure_user(username, public_key, config.get("desktop_password_hash"))
    configure_network()

    STATE_DIR.mkdir(mode=0o700, exist_ok=True)

    STATE_DIR.chmod(0o700)

    with PREPARED_FILE.open("x", encoding="utf-8") as file:
        file.write(config["vm_id"])

    PREPARED_FILE.chmod(0o600)

    print("FreeBSD first-boot configuration completed.")


if __name__ == "__main__":
    apply_firstboot()

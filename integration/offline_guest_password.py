"""Offline, rootless edits to fresh private QCOW2 overlays only.

The local worker calls these before QEMU opens its instance disk. The original
verified backing image is never attached as a writable drive. No guest commands
are executed on the host, and no sudo is invoked by the runtime.
"""
import hashlib
import os
import re
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
APPLIANCE = Path("/opt/chmod777-guestfs")


class OfflineGuestError(RuntimeError):
    pass


def available():
    return bool(shutil.which("guestfish")) and all(
        (APPLIANCE / name).is_file() and os.access(APPLIANCE / name, os.R_OK)
        for name in ("kernel", "initrd", "root", "README.fixed")
    )


def private_disk(disk):
    disk = Path(disk)
    if disk.name != "instance.qcow2" or not re.fullmatch(r"[a-f0-9]{32}", disk.parent.name):
        raise OfflineGuestError("Invalid instance disk path.")
    st = disk.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or disk.parent.is_symlink() or disk.parent.stat().st_mode & 0o077:
        raise OfflineGuestError("Instance disk is not private.")
    return disk.resolve()


def fish(disk, writable, commands, device=None):
    if not available():
        raise OfflineGuestError("Offline guest provisioning is not installed; run the password setup command.")
    env = {**os.environ, "LIBGUESTFS_BACKEND": "direct", "LIBGUESTFS_PATH": str(APPLIANCE)}
    args = ["guestfish", "--rw" if writable else "--ro", "--format=qcow2", "-a", str(disk)]
    if device:
        if not re.fullmatch(r"/dev/[a-zA-Z0-9_/-]+", device) or ".." in device:
            raise OfflineGuestError("Invalid guest filesystem device.")
        args += ["-m", device + ":/"]
    # Guestfish treats literal ':' argument as a command separator. Never pass
    # user-supplied names, passwords, shell snippets, or guest paths as commands.
    for i, command in enumerate(commands):
        if i:
            args.append(":")
        args.extend(command)
    try:
        proc = subprocess.run(args, env=env, capture_output=True, text=True, check=True, timeout=180)
        return proc.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        raise OfflineGuestError("Offline guest filesystem operation failed; the original master was not changed.") from None


def partitions(disk, types):
    listing = fish(disk, False, [["run"], ["list-filesystems"]])
    result=[]
    for line in listing.splitlines():
        dev, sep, fs = line.partition(":")
        if sep and fs.strip() in types and re.fullmatch(r"/dev/[a-zA-Z0-9_/-]+", dev.strip()):
            result.append(dev.strip())
    return result


def locate(disk, types, path, directory=False):
    matches=[]
    for dev in partitions(disk, types):
        try:
            yes=fish(disk,False,[["is-dir" if directory else "is-file",path]],dev)
        except OfflineGuestError:
            continue
        if yes=="true":
            matches.append(dev)
    if len(matches)!=1:
        raise OfflineGuestError("Could not identify exactly one expected guest filesystem.")
    return matches[0]


def upload_verified(disk, dev, source, destination):
    digest=hashlib.sha256(Path(source).read_bytes()).hexdigest()
    observed=fish(disk,True,[["upload",str(source),destination],
                            ["checksum","sha256",destination],["sync"],["umount-all"]],dev)
    if digest not in observed.splitlines():
        raise OfflineGuestError("Guest update checksum verification failed.")


def update_linux_firstboot(disk, os_id="arch-linux"):
    disk=private_disk(disk)

    paths = {
        "arch-linux": "/opt/chmod777/guest_firstboot.py",
        "bedrock-linux": "/bedrock/strata/debian/opt/chmod777/guest_firstboot.py",
    }

    if os_id not in paths:
        raise OfflineGuestError("Unsupported Linux firstboot profile.")

    dst=paths[os_id]
    dev=locate(disk,{"ext4","ext3","ext2","xfs","btrfs"},dst)
    if fish(disk,False,[["is-symlink",dst]],dev)!="false":
        raise OfflineGuestError("Unexpected guest first-boot script symlink.")
    upload_verified(disk,dev,PROJECT/"provisioning/linux/guest_firstboot.py",dst)


def inject_windows_password(disk, vm_id, hostname, username, password):
    from provisioning.windows.unattend import generate_unattend_xml
    disk=private_disk(disk)
    config=generate_unattend_xml(vm_id,"windows-11",hostname,username,password=password)
    dev=locate(disk,{"ntfs"},"/Windows/System32",directory=True)
    panther="/Windows/Panther"
    if fish(disk,False,[["is-dir",panther]],dev)!="true":
        raise OfflineGuestError("Windows Panther folder not found.")
    if any(x.lower()=="unattend.xml" for x in fish(disk,False,[["ls",panther]],dev).splitlines()):
        raise OfflineGuestError("Windows guest already contains an unattended answer file.")
    with tempfile.TemporaryDirectory(prefix="answer-", dir=disk.parent) as tmp:
        answer=Path(tmp)/"Unattend.xml"
        fd=os.open(answer,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,"w",encoding="utf-8") as f:
            f.write(config["xml_content"])
        upload_verified(disk,dev,answer,panther+"/Unattend.xml")
    # Windows Setup processes and removes sensitive answer values. Verify that
    # during live testing; deletion here is not forensic erasure.

"""Prepare a separate FreeBSD password-capable master from the existing QCOW2.

No host root is needed. The native FreeBSD recovery CD updates only a
temporary overlay. The original stays read-only.
"""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

PROJECT=Path(__file__).resolve().parents[1]
PATCH=PROJECT/"provisioning/freebsd/guest_firstboot.py"
FILENAME="freebsd-password-v1.qcow2"
MANIFEST="freebsd-password-v1.json"
GUI_FILENAME="freebsd-xfce-v1.qcow2"
GUI_MANIFEST="freebsd-xfce-v1.json"


def patch_digest():
    return hashlib.sha256(PATCH.read_bytes()).hexdigest()


def _registered_master(root, base_sha, filename, manifest):
    """Accept only the explicitly registered derivative for this script/base."""
    root=Path(root)
    p=root/filename
    m=root/manifest
    if p.is_symlink() or m.is_symlink() or not p.is_file() or not m.is_file():
        return None
    try:
        info=json.loads(m.read_text())
        sha=info["sha256"]
        if (info["source_sha256"]!=base_sha or info["guest_script_sha256"]!=patch_digest()
            or not isinstance(sha,str) or not re.fullmatch(r"[a-f0-9]{64}",sha)
            or p.stat().st_mode & 0o222):
            return None
        return p.name,sha
    except (OSError,ValueError,KeyError,TypeError):
        return None


def derived_master(root, base_sha, *, desktop=True):
    password = _registered_master(root, base_sha, FILENAME, MANIFEST)
    if desktop and password:
        gui = _registered_master(root, base_sha, GUI_FILENAME, GUI_MANIFEST)
        if gui:
            try:
                record = json.loads((Path(root)/GUI_MANIFEST).read_text())
                if record.get("password_source_sha256")==password[1] and record.get("desktop")=="xfce":
                    return gui
            except (OSError, ValueError, TypeError):
                pass
    return password


def main():
    from integration.local_cloud import MASTER_ROOT,verified_master,run_image,CloudError
    from provisioning.catalog_manager import get_template
    state=Path.home()/".local/share/chmod777-portal/vms"
    state.mkdir(mode=0o700,parents=True,exist_ok=True)
    lock=os.open(state/"worker.lock",os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
    try:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise SystemExit("Stop Project Cloud before template maintenance.")
        t=get_template("freebsd")
        # Existing non-FreeBSD VM disks are unrelated. Do not change them.
        for retained in state.iterdir():
            if not retained.is_dir():
                continue
            disk=retained/"instance.qcow2"
            if retained.is_symlink() or not disk.is_file() or disk.is_symlink():
                raise SystemExit("Unrecognized retained VM folder. No files changed.")
            metadata=json.loads(run_image("info","--output=json","-f","qcow2",disk))
            backing=metadata.get("full-backing-filename") or metadata.get("backing-filename")
            if not backing or "freebsd" in Path(backing).name.lower():
                raise SystemExit("A FreeBSD VM is retained, or its backing image cannot be identified. No files changed.")
        root=MASTER_ROOT.resolve()
        base=root/t["template_reference"]
        sha=t["template_sha256"]
        if derived_master(root,sha):
            print("FreeBSD password-capable master is already registered.")
            return
        if (root/FILENAME).exists() or (root/MANIFEST).exists():
            raise SystemExit("An unregistered FreeBSD derivative already exists. No files overwritten.")
        verified_master(base,sha)
        recovery=Path.home()/"chmod777_storage/recovery"
        rescue=recovery/"FreeBSD-14.5-RELEASE-amd64-bootonly.iso"
        checksum=recovery/"CHECKSUM.SHA256-FreeBSD-14.5-RELEASE-amd64"
        if rescue.is_symlink() or not rescue.is_file() or not checksum.is_file():
            raise SystemExit("Verified FreeBSD recovery ISO not found.")
        expected_line=re.compile(r"^SHA256 \("+re.escape(rescue.name)+r"\) = ([a-fA-F0-9]{64})$")
        expected_rescue=next((m.group(1).lower() for line in checksum.read_text().splitlines() if (m:=expected_line.fullmatch(line))),None)
        with rescue.open("rb") as f:observed=hashlib.file_digest(f,"sha256").hexdigest()
        if not expected_rescue or observed!=expected_rescue:
            raise SystemExit("Recovery ISO checksum mismatch.")
        display=subprocess.check_output(["qemu-system-x86_64","-display","help"],text=True,stderr=subprocess.STDOUT)
        if "gtk" not in display.split():
            raise SystemExit("QEMU GTK display is missing. Install qemu-system-gui, then rerun.")
        if min(shutil.disk_usage(x).free for x in (root,Path("/mnt/e")) if x.exists())<5*1024**3:
            raise SystemExit("At least 5 GiB free storage is needed.")
        with tempfile.TemporaryDirectory(prefix=".freebsd-password-",dir=root) as tmp:
            tmp=Path(tmp)
            overlay=tmp/"update.qcow2"
            run_image("create","-f","qcow2","-F","qcow2","-b",base,overlay)
            payload=tmp/"payload"
            payload.mkdir()
            shutil.copyfile(PATCH,payload/"guest_firstboot.py")
            expected=patch_digest()
            # Native FreeBSD recovery shell, with the new QCOW2 overlay
            # mounted at a separate target. Never change the rescue environment.
            (payload/"update.sh").write_text(f"""#!/bin/sh
set -eu
test "$(uname -s)" = FreeBSD
test "$(id -u)" = 0
target=/tmp/chmod777-target
update=/tmp/chmod777-update
mount | grep -F '/dev/vtbd0p2 on /tmp/chmod777-target ' >/dev/null
test -f "$target/opt/chmod777/guest_firstboot.py"
test ! -e "$target/var/db/chmod777/firstboot-completed"
test ! -e "$target/var/db/chmod777/firstboot-prepared"
test ! -e "$target/root/.ssh"
test "$(sha256 -q "$update/guest_firstboot.py")" = "{expected}"
install -m 644 "$update/guest_firstboot.py" "$target/opt/chmod777/guest_firstboot.py"
test "$(sha256 -q "$target/opt/chmod777/guest_firstboot.py")" = "{expected}"
sync
umount "$target"
printf 'CHMOD777-PATCH-OK:{expected}\\n'
echo "Password support installed. Powering off."
/sbin/halt -p
""")
            iso=tmp/"patch.iso"
            subprocess.run(["genisoimage","-quiet","-V","CHMODPATCH","-R","-o",str(iso),str(payload)],check=True,timeout=60)
            serial=tmp/"serial.log"
            print("At the FreeBSD boot menu in QEMU, press Space, then 5 until Cons: Serial is selected.",flush=True)
            print("Continue in THIS terminal (the guest serial console). Boot Installer, select Shell, not Install.",flush=True)
            print("At the guest shell prompt, paste this one line:",flush=True)
            print("mkdir -p /tmp/chmod777-target /tmp/chmod777-update && mount -t ufs /dev/vtbd0p2 /tmp/chmod777-target && mount -t cd9660 -o ro /dev/cd1 /tmp/chmod777-update && sh /tmp/chmod777-update/update.sh",flush=True)
            subprocess.run(["qemu-system-x86_64","-no-user-config","-machine","pc,accel=kvm","-cpu","host","-smp","2","-m","2048",
                "-drive",f"file={overlay},format=qcow2,if=virtio",
                "-drive",f"file={rescue},format=raw,media=cdrom,readonly=on,if=ide,index=2",
                "-drive",f"file={iso},format=raw,media=cdrom,readonly=on,if=ide,index=3",
                "-boot","order=d","-display","gtk","-vga","std","-nic","none","-monitor","none",
                "-chardev",f"stdio,id=guestconsole,logfile={serial},logappend=off,signal=off",
                "-serial","chardev:guestconsole","-parallel","none","-no-reboot"],check=True)
            if not serial.is_file() or f"CHMOD777-PATCH-OK:{expected}" not in serial.read_text(errors="replace"):
                raise SystemExit("Guest did not confirm the update. Original master unchanged.")
            output=tmp/"standalone.qcow2"
            # Convert the patched overlay to a standalone derivative; never
            # remove or overwrite the source image.
            subprocess.run(["qemu-img","convert","-O","qcow2","-c",str(overlay),str(output)],check=True,timeout=1800)
            run_image("check",output)
            with output.open("rb") as f:digest=hashlib.file_digest(f,"sha256").hexdigest()
            output.chmod(0o400)
            verified_master(output,digest)
            info={"source_sha256":sha,"guest_script_sha256":expected,"sha256":digest}
            record=tmp/"manifest.json"
            record.write_text(json.dumps(info))
            record.chmod(0o600)
            os.link(output,root/FILENAME)
            try:os.link(record,root/MANIFEST)
            except BaseException:
                (root/FILENAME).unlink()
                raise
            print("FreeBSD password-capable derivative registered. Original master preserved.")
    finally:
        os.close(lock)


if __name__=="__main__":
    if sys.argv[1:]:
        raise SystemExit("Launch without arguments. The serial console accepts guest input directly.")
    if not sys.stdin.isatty():
        raise SystemExit("Run from an interactive PowerShell window, without a pipe.")
    main()

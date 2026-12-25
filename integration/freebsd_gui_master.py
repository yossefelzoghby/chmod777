"""Build a separate XFCE template using the existing password-enabled FreeBSD image."""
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

from integration.freebsd_password_master import (
    PATCH, patch_digest, derived_master, GUI_FILENAME as FILENAME, GUI_MANIFEST as MANIFEST
)

GUEST_SCRIPT=r"""
#!/bin/sh
set -eu
target=/tmp/chmod777-target
test "$(uname -s)" = FreeBSD
test "$(id -u)" = 0
mount | grep -F '/dev/vtbd0p2 on /tmp/chmod777-target ' >/dev/null
test ! -e "$target/var/db/chmod777/firstboot-completed"
test ! -e "$target/var/db/chmod777/firstboot-prepared"
test ! -e "$target/root/.ssh"
test "$(sha256 -q "$target/opt/chmod777/guest_firstboot.py")" = "@EXPECTED@"
echo "Preparing network for official package download..."
ifconfig vtnet0 up
dhclient vtnet0
test -s /etc/resolv.conf
backup="$target/etc/resolv.conf.chmod777-gui-backup"
test ! -e "$backup"
had_dns=0
if test -e "$target/etc/resolv.conf" || test -L "$target/etc/resolv.conf"; then
    mv "$target/etc/resolv.conf" "$backup"
    had_dns=1
fi
dev_mounted=0
cleanup() {
    if [ "$dev_mounted" -eq 1 ]; then umount "$target/dev" || return 1; dev_mounted=0; fi
    rm -f "$target/etc/resolv.conf"
    if [ "$had_dns" -eq 1 ]; then mv "$backup" "$target/etc/resolv.conf"; fi
}
trap cleanup EXIT
cp /etc/resolv.conf "$target/etc/resolv.conf"
mount -t devfs devfs "$target/dev"
dev_mounted=1
echo "Installing XFCE, Xorg and LightDM. This downloads desktop packages, not an OS image."
chroot "$target" /usr/bin/env ASSUME_ALWAYS_YES=yes /usr/sbin/pkg install -y xorg xfce lightdm lightdm-gtk-greeter xf86-video-vesa
chroot "$target" /usr/sbin/pkg info -e xfce
chroot "$target" /usr/sbin/pkg info -e lightdm
test -x "$target/usr/local/bin/startxfce4"
test -f "$target/usr/local/share/xsessions/xfce.desktop"
chroot "$target" /usr/sbin/sysrc dbus_enable=YES lightdm_enable=YES
mkdir -p "$target/usr/local/etc/lightdm/lightdm.conf.d"
cat > "$target/usr/local/etc/lightdm/lightdm.conf.d/60-chmod777.conf" <<'EOF'
[Seat:*]
greeter-session=lightdm-gtk-greeter
user-session=xfce
greeter-hide-users=true
greeter-show-manual-login=true
allow-guest=false
EOF
mkdir -p "$target/usr/local/etc/X11/xorg.conf.d"
cat > "$target/usr/local/etc/X11/xorg.conf.d/20-chmod777-vesa.conf" <<'EOF'
Section "Device"
    Identifier "QEMU Standard VGA"
    Driver "vesa"
EndSection
EOF
chroot "$target" /usr/sbin/pkg clean -ay
cleanup
trap - EXIT
test "$(sha256 -q "$target/opt/chmod777/guest_firstboot.py")" = "@EXPECTED@"
sync
umount "$target"
printf 'CHMOD777-GUI-OK:@EXPECTED@\n'
echo "XFCE installation finished. Close the QEMU window to register the image."
"""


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
        # The existing CLI and password images (and retained VM) are never overwritten.
        root=MASTER_ROOT.resolve()
        sha=t["template_sha256"]
        password=derived_master(root,sha,desktop=False)
        if not password:
            raise SystemExit("Complete the FreeBSD password update before installing XFCE.")
        base=root/password[0]
        password_sha=password[1]
        selected=derived_master(root,sha)
        if selected and selected[0]==FILENAME:
            print("FreeBSD XFCE desktop master is already registered.")
            return
        if (root/FILENAME).exists() or (root/MANIFEST).exists():
            raise SystemExit("An unregistered GUI derivative already exists. No files overwritten.")
        verified_master(base,password_sha)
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
        if min(shutil.disk_usage(x).free for x in (root,Path("/mnt/e")) if x.exists())<10*1024**3:
            raise SystemExit("At least 10 GiB free storage is needed.")
        with tempfile.TemporaryDirectory(prefix=".freebsd-gui-",dir=root) as tmp:
            tmp=Path(tmp)
            overlay=tmp/"update.qcow2"
            run_image("create","-f","qcow2","-F","qcow2","-b",base,overlay)
            payload=tmp/"payload"
            payload.mkdir()
            expected=patch_digest()
            # Run the official signed package installer in the mounted, pristine clone.
            (payload/"update.sh").write_text(GUEST_SCRIPT.replace("@EXPECTED@",expected))
            iso=tmp/"patch.iso"
            subprocess.run(["genisoimage","-quiet","-V","CHMODPATCH","-R","-o",str(iso),str(payload)],check=True,timeout=60)
            serial=tmp/"serial.log"
            print("Only the trusted recovery VM temporarily receives outbound network access to fetch signed packages; regular portal networking is unchanged.",flush=True)
            print("At the FreeBSD boot menu in QEMU, press Space, then 5 until Cons: Serial is selected.",flush=True)
            print("Continue in THIS terminal (the guest serial console). Boot Installer, select Shell, not Install.",flush=True)
            print("In the guest Shell, run: sh -i <>/dev/cuau0 >&0 2>&0 if the terminal does not show a # prompt. Then paste this one line in the serial terminal:",flush=True)
            print("mkdir -p /tmp/chmod777-target /tmp/chmod777-update && mount -t ufs /dev/vtbd0p2 /tmp/chmod777-target && mount -t cd9660 -o ro /dev/cd1 /tmp/chmod777-update && sh /tmp/chmod777-update/update.sh",flush=True)
            subprocess.run(["qemu-system-x86_64","-no-user-config","-machine","pc,accel=kvm","-cpu","host","-smp","2","-m","2048",
                "-drive",f"file={overlay},format=qcow2,if=virtio",
                "-drive",f"file={rescue},format=raw,media=cdrom,readonly=on,if=ide,index=2",
                "-drive",f"file={iso},format=raw,media=cdrom,readonly=on,if=ide,index=3",
                "-boot","order=d","-display","gtk","-vga","std","-nic","user,model=virtio-net-pci,ipv6=off","-monitor","none",
                "-chardev",f"stdio,id=guestconsole,logfile={serial},logappend=off,signal=off",
                "-serial","chardev:guestconsole","-parallel","none","-no-reboot"],check=True)
            if not serial.is_file() or f"CHMOD777-GUI-OK:{expected}" not in serial.read_text(errors="replace"):
                raise SystemExit("Guest did not confirm desktop installation. Existing masters unchanged.")
            output=tmp/"standalone.qcow2"
            # Convert the patched overlay to a standalone derivative; never
            # remove or overwrite the source image.
            subprocess.run(["qemu-img","convert","-O","qcow2","-c",str(overlay),str(output)],check=True,timeout=1800)
            run_image("check",output)
            with output.open("rb") as f:digest=hashlib.file_digest(f,"sha256").hexdigest()
            output.chmod(0o400)
            verified_master(output,digest)
            info={"source_sha256":sha,"password_source_sha256":password_sha,"desktop":"xfce","guest_script_sha256":expected,"sha256":digest}
            record=tmp/"manifest.json"
            record.write_text(json.dumps(info))
            record.chmod(0o600)
            os.link(output,root/FILENAME)
            try:os.link(record,root/MANIFEST)
            except BaseException:
                (root/FILENAME).unlink()
                raise
            print("FreeBSD XFCE desktop template registered. Both previous masters preserved.")
    finally:
        os.close(lock)


if __name__=="__main__":
    if sys.argv[1:]:
        raise SystemExit("Launch without arguments. The serial console accepts guest input directly.")
    if not sys.stdin.isatty():
        raise SystemExit("Run from an interactive PowerShell window, without a pipe.")
    main()

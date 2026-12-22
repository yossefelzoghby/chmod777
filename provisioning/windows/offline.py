import os
import fcntl
import stat
import time
import tempfile
import subprocess

from pathlib import Path

from provisioning.template_manager import (
    get_instance_path,
    get_template_path,
    get_disk_info
)


class OfflineCleanupError(RuntimeError):
    pass


def run(*args):
    return subprocess.run(
        args,
        check=True,
        capture_output=True,
        text=True,
        timeout=120
    )


def privileged(*args):
    return run("sudo", "-n", *args)


def sync_file(path, expected_size=None):
    path = Path(path)

    with os.fdopen(
        os.open(path, os.O_RDONLY | os.O_NOFOLLOW),
        "rb"
    ) as file:
        info = os.fstat(file.fileno())

        if not stat.S_ISREG(info.st_mode):
            raise ValueError("Invalid artifact type.")

        if info.st_size <= 0:
            raise ValueError("Empty provisioning artifact.")

        if expected_size is not None:
            if info.st_size != expected_size:
                raise ValueError("Invalid artifact size.")

        if info.st_uid != os.getuid():
            raise ValueError("Invalid artifact owner.")

        if info.st_mode & 0o077:
            raise ValueError("Insecure artifact permissions.")

        os.fsync(file.fileno())


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)

    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def publish_file(source, destination, expected_size=None):
    sync_file(source, expected_size)
    os.link(source, destination)

    try:
        sync_directory(Path(destination).parent)
    except Exception:
        Path(destination).unlink()
        raise


def inject_windows_answer(
    vm_id, disk_path, xml_content, *, os_id="windows-10"
):
    if os_id not in {"windows-10", "windows-11"}:
        raise ValueError("Unsupported offline provisioning OS.")

    disk = Path(disk_path)
    expected = get_instance_path(vm_id)
    master = get_template_path(os_id)

    if disk != expected or disk.is_symlink():
        raise ValueError("Invalid instance disk.")

    sync_file(disk)

    info = get_disk_info(disk)

    if info.get("full-backing-filename") != str(master.resolve()):
        raise ValueError("Invalid backing template.")

    if info.get("format") != "qcow2":
        raise ValueError("Invalid instance format.")

    if info.get("format-specific", {}).get("data", {}).get("data-file"):
        raise ValueError("External data file forbidden.")

    nbd = "/dev/nbd0"
    partition = "/dev/nbd0p3"
    size_path = Path("/sys/block/nbd0/size")

    lock = os.open(
        disk.parent / ".windows-offline.lock",
        os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW,
        0o600
    )

    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

        if size_path.read_text().strip() != "0":
            raise RuntimeError("NBD device is occupied.")

        mount = Path(tempfile.mkdtemp(
            prefix="windows-mount-",
            dir=disk.parent
        ))

        connected = False

        try:
            privileged(
                "qemu-nbd", "--format=qcow2",
                f"--connect={nbd}", str(disk)
            )
            connected = True

            privileged("udevadm", "settle")

            for _ in range(20):
                if Path(partition).exists():
                    break
                time.sleep(1)
            else:
                raise RuntimeError("Windows partition missing.")

            filesystem = privileged(
                "blkid", "-s", "TYPE", "-o", "value",
                partition
            ).stdout.strip()

            if filesystem != "ntfs":
                raise RuntimeError("Unexpected filesystem.")

            privileged(
                "ntfs-3g", "-o",
                "rw,norecover,nosuid,nodev,noexec,umask=077",
                partition, str(mount)
            )

            if not os.path.ismount(mount):
                raise RuntimeError("Windows mount failed.")

            windows = mount / "Windows"
            panther = windows / "Panther"

            for directory in (windows, panther):
                privileged("test", "-d", str(directory))
                privileged("test", "!", "-L", str(directory))

            privileged(
                "test", "-d", str(windows / "System32")
            )

            target = panther / "Unattend.xml"

            existing = privileged(
                "find", str(panther), "-maxdepth", "1",
                "-iname", "unattend.xml", "-print", "-quit"
            ).stdout.strip()

            if existing:
                raise FileExistsError("Existing answer file.")

            with tempfile.TemporaryDirectory(
                dir=disk.parent
            ) as temp:
                answer = Path(temp) / "Unattend.xml"

                with answer.open("x", encoding="utf-8") as file:
                    file.write(xml_content)
                    file.flush()
                    os.fsync(file.fileno())

                privileged("cp", "--", str(answer), str(target))
                privileged("cmp", str(answer), str(target))
                privileged("sync", "-f", str(mount))

        finally:
            try:
                if os.path.ismount(mount):
                    privileged("umount", str(mount))

                if connected:
                    privileged("qemu-nbd", "--disconnect", nbd)

                mount.rmdir()

            except Exception as exc:
                raise OfflineCleanupError(
                    "Offline cleanup failed; instance preserved."
                ) from exc

        run("qemu-img", "check", str(disk))
        sync_file(disk)
        sync_directory(disk.parent)

    finally:
        os.close(lock)

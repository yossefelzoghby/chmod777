import os
import re
import json
import stat
import hashlib
import tempfile
import subprocess

from pathlib import Path

from .validators import (
    VMError,
    validate_uuid,
    validate_integer,
)

GIB = 1024 ** 3


class RealDiskManager:

    def __init__(
        self,
        approved_templates,
        hypervisor,
        storage_root="/var/lib/libvirt/images/chmod777",
        minimum_free_gib=10,
    ):
        self.root = Path(storage_root).absolute()

        self.templates = self.root / "templates"
        self.instances = self.root / "instances"

        self.approved_templates = dict(
            approved_templates
        )

        self.hypervisor = hypervisor

        self.minimum_free_bytes = (
            minimum_free_gib * GIB
        )

        self._verify_path(self.templates)
        self._verify_path(self.instances)

        runtime = self._verify_path(
            self.root / "runtime"
        )

        self.receipts = runtime / "disk_releases"

        self.receipts.mkdir(
            mode=0o700,
            exist_ok=True,
        )

        self._verify_path(self.receipts)

        if self.receipts.stat().st_mode & 0o077:
            raise VMError(
                "UNPROTECTED_RECEIPTS",
                "Release receipts must be private.",
            )

    def _verify_path(self, path):
        path = Path(path).absolute()

        try:
            resolved = path.resolve(strict=True)

        except (OSError, RuntimeError):
            raise VMError(
                "PATH_UNAVAILABLE",
                "Storage path is unavailable.",
            ) from None

        if (
            resolved != path
            or not resolved.is_relative_to(self.root)
        ):
            raise VMError(
                "INVALID_PATH",
                "Unsafe storage path.",
            )

        return resolved

    def _verify_file(self, path):
        path = self._verify_path(path)

        metadata = path.stat()

        if (
            not stat.S_ISREG(metadata.st_mode)
            or metadata.st_nlink != 1
            or metadata.st_mode & 0o002
        ):
            raise VMError(
                "INVALID_STORAGE_FILE",
                "Unsafe storage file.",
            )

        return path

    def _run(self, arguments):
        try:
            return subprocess.run(
                arguments,
                shell=False,
                capture_output=True,
                text=True,
                timeout=120,
                check=True,
                env={
                    "PATH": "/usr/bin:/bin",
                    "LC_ALL": "C",
                },
            ).stdout

        except (
            subprocess.SubprocessError,
            OSError,
        ):
            raise VMError(
                "STORAGE_OPERATION_FAILED",
                "Virtual disk operation failed.",
            ) from None

    def _json(self, arguments, expected_type):
        try:
            result = json.loads(
                self._run(arguments)
            )

        except (json.JSONDecodeError, TypeError):
            raise VMError(
                "INVALID_IMAGE",
                "Invalid image metadata.",
            ) from None

        if not isinstance(result, expected_type):
            raise VMError(
                "INVALID_IMAGE",
                "Invalid image metadata.",
            )

        return result

    def _image_info(self, path):
        path = self._verify_file(path)

        info = self._json(
            [
                "/usr/bin/qemu-img",
                "info",
                "-f",
                "qcow2",
                "--output=json",
                str(path),
            ],
            dict,
        )

        size = info.get("virtual-size")

        if (
            info.get("format") != "qcow2"
            or type(size) is not int
            or size <= 0
        ):
            raise VMError(
                "INVALID_IMAGE_FORMAT",
                "Invalid QCOW2 image.",
            )

        data = info.get(
            "format-specific",
            {},
        ).get("data", {})

        if (
            data.get("data-file")
            or data.get("data-file-raw")
        ):
            raise VMError(
                "INVALID_IMAGE",
                "External image data files are forbidden.",
            )

        return info

    def _check_free_space(self, additional=0):
        stats = os.statvfs(self.instances)

        free = (
            stats.f_bavail * stats.f_frsize
        )

        if free < self.minimum_free_bytes + additional:
            raise VMError(
                "INSUFFICIENT_STORAGE",
                "Host storage below safety threshold.",
            )

        return free

    def _resolve_template(self, template_id):
        entry = self.approved_templates.get(
            template_id
        )

        if (
            not entry
            or entry.get("approved") is not True
        ):
            raise VMError(
                "TEMPLATE_NOT_APPROVED",
                "Template is not approved.",
            )

        filename = entry.get("filename")
        checksum = entry.get("sha256")

        if (
            not isinstance(filename, str)
            or Path(filename).name != filename
            or not filename.endswith(".qcow2")
            or not isinstance(checksum, str)
            or not re.fullmatch(
                r"[0-9a-fA-F]{64}",
                checksum,
            )
        ):
            raise VMError(
                "INVALID_TEMPLATE",
                "Invalid template reference.",
            )

        path = self._verify_file(
            self.templates / filename
        )

        metadata = path.stat()

        if (
            metadata.st_uid != 0
            or metadata.st_mode & 0o222
        ):
            raise VMError(
                "UNPROTECTED_TEMPLATE",
                "Template must be root-owned and read-only.",
            )

        with path.open("rb") as image:
            digest = hashlib.file_digest(
                image,
                "sha256",
            ).hexdigest()

        if digest != checksum.lower():
            raise VMError(
                "TEMPLATE_CHECKSUM_FAILED",
                "Template checksum verification failed.",
            )

        info = self._image_info(path)

        if (
            info.get("backing-filename")
            or info.get("full-backing-filename")
        ):
            raise VMError(
                "INVALID_BACKING_CHAIN",
                "Master image must have no backing image.",
            )

        return path, info

    def _disk_path(self, owner_id, vm_id):
        return (
            self.instances
            / validate_uuid(owner_id)
            / validate_uuid(vm_id)
            / "disk.qcow2"
        )

    def _assert_owner(self, disk, owner_id):
        owner_id = validate_uuid(owner_id)

        if disk.get("owner_id") != owner_id:
            raise VMError(
                "FORBIDDEN",
                "Disk ownership mismatch.",
            )

        return (
            validate_uuid(disk["disk_id"]),
            owner_id,
        )

    def _grant_qemu_access(
        self,
        path,
        directory=False,
    ):
        self._run([
            "/usr/bin/setfacl",
            "-m",
            f"u:libvirt-qemu:{'--x' if directory else 'rw-'}",
            str(path),
        ])

    @staticmethod
    def _sync_dir(path):
        fd = os.open(
            path,
            os.O_RDONLY
            | os.O_DIRECTORY
            | os.O_NOFOLLOW,
        )

        try:
            os.fsync(fd)

        finally:
            os.close(fd)

    def _receipt_path(self, disk, owner_id):
        disk_id, owner_id = self._assert_owner(
            disk,
            owner_id,
        )

        return (
            self.receipts
            / f"{owner_id}-{disk_id}.json"
        )

    def _read_receipt(self, disk, owner_id):
        path = self._receipt_path(
            disk,
            owner_id,
        )

        try:
            path.lstat()

        except FileNotFoundError:
            return None

        verified = self._verify_file(path)

        if verified.stat().st_mode & 0o077:
            raise VMError(
                "UNPROTECTED_RECEIPTS",
                "Invalid release receipt permissions.",
            )

        try:
            record = json.loads(
                verified.read_text(encoding="utf-8")
            )

            if (
                record["disk_id"] != disk["disk_id"]
                or record["owner_id"] != owner_id
                or record["state"] not in {
                    "prepared",
                    "confirmed",
                }
            ):
                raise ValueError

        except (
            ValueError,
            KeyError,
            TypeError,
            OSError,
        ):
            raise VMError(
                "INVALID_RELEASE_RECEIPT",
                "Invalid release receipt.",
            ) from None

        return record

    def _write_receipt(
        self,
        disk,
        owner_id,
        state,
        inode,
    ):
        path = self._receipt_path(
            disk,
            owner_id,
        )

        record = {
            "disk_id": disk["disk_id"],
            "owner_id": owner_id,
            "state": state,
            "inode": inode,
        }

        fd, temporary = tempfile.mkstemp(
            dir=self.receipts,
            prefix=".receipt-",
        )

        try:
            with os.fdopen(
                fd,
                "w",
                encoding="utf-8",
            ) as output:
                json.dump(record, output)
                output.flush()
                os.fsync(output.fileno())

            os.replace(
                temporary,
                path,
            )

            self._sync_dir(self.receipts)

        finally:
            if os.path.lexists(temporary):
                os.unlink(temporary)

    @staticmethod
    def _absent(path):
        try:
            path.lstat()

        except FileNotFoundError:
            return True

        return False

    def confirmed_release(self, disk, owner_id):
        record = self._read_receipt(
            disk,
            owner_id,
        )

        if (
            record is None
            or record["state"] != "confirmed"
        ):
            return False

        path = self._disk_path(
            owner_id,
            disk["disk_id"],
        )

        if not self._absent(path):
            raise VMError(
                "STORAGE_RELEASE_CONFLICT",
                "Released disk path exists again.",
            )

        self.hypervisor.assert_disk_unused(path)

        return True

    def create_overlay(
        self,
        vm_id,
        owner_id,
        template_id,
        disk_gib,
    ):
        vm_id = validate_uuid(vm_id)
        owner_id = validate_uuid(owner_id)

        validate_integer(
            disk_gib,
            5,
            2048,
            "disk",
        )

        self._check_free_space(disk_gib * GIB)

        base, info = self._resolve_template(
            template_id
        )

        requested = disk_gib * GIB

        if requested < info["virtual-size"]:
            raise VMError(
                "INVALID_DISK_SIZE",
                "Disk is smaller than base image.",
            )

        disk = {
            "disk_id": vm_id,
            "owner_id": owner_id,
            "template_id": template_id,
            "format": "qcow2",
            "virtual_size_gib": disk_gib,
            "physical_size_bytes": None,
            "allocated": True,
            "simulated": False,
        }

        if self._read_receipt(disk, owner_id) is not None:
            raise VMError(
                "DISK_ALREADY_EXISTS",
                "Disk identity cannot be reused.",
            )

        path = self._disk_path(
            owner_id,
            vm_id,
        )

        owner = path.parent.parent

        owner.mkdir(
            mode=0o700,
            exist_ok=True,
        )

        self._verify_path(owner)

        self._grant_qemu_access(
            owner,
            directory=True,
        )

        try:
            path.parent.mkdir(
                mode=0o700,
                exist_ok=False,
            )

        except FileExistsError:
            raise VMError(
                "DISK_ALREADY_EXISTS",
                "VM storage already exists.",
            ) from None

        try:
            self._verify_path(path.parent)

            self._grant_qemu_access(
                path.parent,
                directory=True,
            )

            self._run([
                "/usr/bin/qemu-img",
                "create",
                "-f",
                "qcow2",
                "-F",
                "qcow2",
                "-b",
                str(base),
                str(path),
                str(requested),
            ])

            self._verify_file(path)

            os.chmod(path, 0o600)

            self._grant_qemu_access(path)

            result = self.inspect_disk(
                disk,
                owner_id,
            )

            self._sync_dir(path.parent)
            self._sync_dir(owner)

            return result

        except BaseException:
            try:
                if not self._absent(path):
                    self._verify_file(path)

                    self.hypervisor.assert_disk_unused(
                        path
                    )

                    path.unlink()

                path.parent.rmdir()
                self._sync_dir(owner)

            except Exception:
                raise VMError(
                    "STORAGE_RECOVERY_REQUIRED",
                    "Partial storage requires reconciliation.",
                ) from None

            raise

    def inspect_disk(self, disk, owner_id):
        disk_id, owner_id = self._assert_owner(
            disk,
            owner_id,
        )

        if not disk.get("allocated"):
            raise VMError(
                "DISK_MISSING",
                "Disk is not allocated.",
            )

        path = self._verify_file(
            self._disk_path(owner_id, disk_id)
        )

        base, _ = self._resolve_template(
            disk["template_id"]
        )

        info = self._image_info(path)

        backing = info.get("full-backing-filename")

        if (
            not backing
            or self._verify_path(Path(backing)) != base
            or info.get("backing-filename-format") != "qcow2"
        ):
            raise VMError(
                "INVALID_BACKING_CHAIN",
                "Unexpected backing image.",
            )

        chain = self._json(
            [
                "/usr/bin/qemu-img",
                "info",
                "-f",
                "qcow2",
                "--backing-chain",
                "--output=json",
                str(path),
            ],
            list,
        )

        if (
            len(chain) != 2
            or chain[1].get("format") != "qcow2"
            or self._verify_path(
                Path(chain[1]["filename"])
            ) != base
        ):
            raise VMError(
                "INVALID_BACKING_CHAIN",
                "Unexpected disk backing chain.",
            )

        return {
            **disk,

            "virtual_size_gib": (
                info["virtual-size"] / GIB
            ),

            "physical_size_bytes": (
                path.stat().st_blocks * 512
            ),
        }

    def get_internal_path(self, disk, owner_id):
        self.inspect_disk(
            disk,
            owner_id,
        )

        return self._disk_path(
            owner_id,
            disk["disk_id"],
        )

    def resize_disk(
        self,
        disk,
        owner_id,
        new_size,
    ):
        validate_integer(
            new_size,
            5,
            2048,
            "disk",
        )

        current = self.inspect_disk(
            disk,
            owner_id,
        )

        old = current["virtual_size_gib"]

        if new_size < old:
            raise VMError(
                "DISK_SHRINK_FORBIDDEN",
                "Disk shrinking is forbidden.",
            )

        path = self._disk_path(
            owner_id,
            disk["disk_id"],
        )

        self.hypervisor.assert_disk_unused(
            path,
            allow_inactive_vm=disk["disk_id"],
        )

        self._check_free_space(
            int((new_size - old) * GIB)
        )

        if new_size > old:
            self._run([
                "/usr/bin/qemu-img",
                "resize",
                "-f",
                "qcow2",
                str(path),
                str(new_size * GIB),
            ])

        updated = self.inspect_disk(
            disk,
            owner_id,
        )

        if updated["virtual_size_gib"] != new_size:
            raise VMError(
                "RESIZE_UNCONFIRMED",
                "Disk expansion not confirmed.",
            )

        disk.update(updated)

        return disk

    def delete_disk(self, disk, owner_id):
        self._assert_owner(
            disk,
            owner_id,
        )

        if self.confirmed_release(disk, owner_id):
            disk.update(
                allocated=False,
                physical_size_bytes=0,
            )

            return disk

        self.inspect_disk(
            disk,
            owner_id,
        )

        path = self._verify_file(
            self._disk_path(
                owner_id,
                disk["disk_id"],
            )
        )

        self.hypervisor.assert_disk_unused(path)

        inode = path.stat().st_ino

        previous = self._read_receipt(
            disk,
            owner_id,
        )

        if (
            previous
            and previous["inode"] != inode
        ):
            raise VMError(
                "STORAGE_RELEASE_CONFLICT",
                "Disk changed during release.",
            )

        self._write_receipt(
            disk,
            owner_id,
            "prepared",
            inode,
        )

        try:
            self._verify_file(path)

            if path.stat().st_ino != inode:
                raise VMError(
                    "STORAGE_RELEASE_CONFLICT",
                    "Disk changed during release.",
                )

            path.unlink()

            self._sync_dir(path.parent)

        except OSError:
            raise VMError(
                "DISK_DELETE_FAILED",
                "Disk deletion not confirmed.",
            ) from None

        if not self._absent(path):
            raise VMError(
                "STORAGE_RELEASE_UNCONFIRMED",
                "Disk still exists.",
            )

        self._write_receipt(
            disk,
            owner_id,
            "confirmed",
            inode,
        )

        disk.update(
            allocated=False,
            physical_size_bytes=0,
        )

        try:
            path.parent.rmdir()

        except OSError:
            pass

        return disk

    def delete_base_image(self, template_id):
        raise VMError(
            "PROTECTED_TEMPLATE",
            "Master images cannot be deleted by the engine.",
        )   
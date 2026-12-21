import hashlib
import os
import stat
import shutil
import subprocess
import tempfile
import uuid

from pathlib import Path

from provisioning import template_registry as registry
from provisioning import template_manager as tm

from provisioning.image_manager import (
    initialize_storage,
    QUARANTINE_DIR
)


def quarantine_import(path):

    initialize_storage()

    if QUARANTINE_DIR.is_symlink():
        raise ValueError("Invalid quarantine directory.")

    destination = QUARANTINE_DIR / (
        f"template-{uuid.uuid4().hex}.qcow2"
    )

    path.chmod(0o600)

    os.link(path, destination)

    path.unlink()

    return destination


def validate_imported_disk(path, metadata):

    info = tm.get_disk_info(path)

    if info.get("format") != "qcow2":
        raise ValueError("Invalid master disk format.")

    if (
        info.get("backing-filename")
        or info.get("full-backing-filename")
    ):
        raise ValueError("Unexpected backing file.")

    specific = info.get("format-specific", {}).get("data", {})

    if specific.get("data-file"):
        raise ValueError("External disk data is forbidden.")

    if info.get("encrypted"):
        raise ValueError("Encrypted templates are unsupported.")

    minimum = metadata["resources"]["disk_gib"] * 1024 ** 3

    if info.get("virtual-size", 0) < minimum:
        raise ValueError("Insufficient template disk capacity.")

    subprocess.run(
        [
            "qemu-img",
            "check",
            "-f", "qcow2",
            str(path)
        ],
        capture_output=True,
        check=True,
        timeout=600
    )

    return info


def import_template(os_id, source_path):
    """
    Import a verified master from a trusted local
    administrator-supplied path.

    Never expose this function directly to browser users.
    """

    metadata = registry.get_expected_metadata(os_id)

    initialize_storage()

    destination = tm.get_template_path(os_id)

    record_path = registry.get_registry_path(os_id)

    if destination.exists() or destination.is_symlink():
        raise FileExistsError("Master template already exists.")

    if record_path.exists():
        raise FileExistsError("Template already registered.")

    source = Path(source_path).expanduser().absolute()

    if source.is_symlink():
        raise ValueError("Symbolic source paths are forbidden.")

    if source.resolve(strict=True) != source:
        raise ValueError("Noncanonical source path.")

    if not source.is_file():
        raise ValueError("Source is not a regular file.")

    temporary_path = None

    created_destination = False

    try:

        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK

        with os.fdopen(
            os.open(source, flags),
            "rb"
        ) as original:

            initial = os.fstat(original.fileno())

            if not stat.S_ISREG(initial.st_mode):
                raise ValueError("Invalid source file type.")

            if initial.st_size <= 0:
                raise ValueError("Empty template image.")

            if shutil.disk_usage(destination.parent).free < initial.st_size:
                raise ValueError("Insufficient storage capacity.")

            digest = hashlib.sha256()

            copied_bytes = 0

            with tempfile.NamedTemporaryFile(
                dir=destination.parent,
                prefix="template-import-",
                suffix=".part",
                delete=False
            ) as temporary:

                temporary_path = Path(temporary.name)

                while chunk := original.read(1024 * 1024):

                    copied_bytes += len(chunk)

                    if copied_bytes > initial.st_size:
                        raise ValueError(
                            "Source image changed during import."
                        )

                    digest.update(chunk)

                    temporary.write(chunk)

                temporary.flush()
                os.fsync(temporary.fileno())

            final = os.fstat(original.fileno())

            if (
                final.st_size != initial.st_size
                or final.st_mtime_ns != initial.st_mtime_ns
                or final.st_ctime_ns != initial.st_ctime_ns
                or copied_bytes != initial.st_size
            ):
                raise ValueError(
                    "Source image changed during import."
                )

        if digest.hexdigest() != metadata["template_sha256"]:

            quarantine_import(temporary_path)

            temporary_path = None

            raise ValueError("Template checksum mismatch.")

        try:

            validate_imported_disk(
                temporary_path,
                metadata
            )

        except (
            ValueError,
            subprocess.SubprocessError
        ):

            quarantine_import(temporary_path)

            temporary_path = None

            raise

        temporary_path.chmod(0o400)

        os.link(temporary_path, destination)

        created_destination = True

        result = registry.register_template(os_id)

        created_destination = False

        return {
            **result,
            "imported": True,
            "source_preserved": True,
            "approved_for_deployment": False
        }

    except Exception:

        if created_destination:
            destination.unlink(missing_ok=True)

        raise

    finally:

        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
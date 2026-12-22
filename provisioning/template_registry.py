import json
import os
import re
import stat
import tempfile

from datetime import datetime, timezone
from pathlib import Path

from provisioning.catalog_manager import get_template

from provisioning.image_manager import (
    STORAGE_ROOT,
    initialize_storage
)

from provisioning.template_manager import (
    verify_template
)


REGISTRY_DIR = STORAGE_ROOT / "template_registry"


def initialize_registry():

    initialize_storage()

    if REGISTRY_DIR.is_symlink():
        raise ValueError("Symbolic registry paths are forbidden.")

    REGISTRY_DIR.mkdir(mode=0o700, exist_ok=True)

    if not REGISTRY_DIR.is_dir():
        raise ValueError("Invalid registry directory.")

    REGISTRY_DIR.chmod(0o700)

    return REGISTRY_DIR


def get_expected_metadata(os_id):

    template = get_template(os_id)

    if template.get("verification_status") != "locally_verified":
        raise ValueError("Template has no accepted local evidence.")

    checksum = template.get("template_sha256")

    if not isinstance(checksum, str):
        raise ValueError("Missing template checksum.")

    if not re.fullmatch(r"[a-f0-9]{64}", checksum):
        raise ValueError("Invalid template checksum.")

    if template.get("template_format") != "qcow2":
        raise ValueError("Unsupported template format.")

    if template.get("template_reference") != f"{os_id}.qcow2":
        raise ValueError("Invalid template reference.")

    return template


def get_registry_path(os_id):

    get_expected_metadata(os_id)

    if not re.fullmatch(r"[a-z0-9-]+", os_id):
        raise ValueError("Invalid OS identifier.")

    initialize_registry()

    path = REGISTRY_DIR / f"{os_id}.json"

    if path.is_symlink():
        raise ValueError("Symbolic registry records are forbidden.")

    return path


def check_master(os_id):

    metadata = get_expected_metadata(os_id)

    result = verify_template(
        os_id,
        metadata["template_sha256"]
    )

    if result.get("integrity_verified") is not True:
        raise ValueError("Master checksum verification failed.")

    if result.get("read_only") is not True:
        raise ValueError("Master disk is not read-only.")

    if result.get("disk_validation_passed") is not True:
        raise ValueError("Master disk validation failed.")

    if result.get("format") != "qcow2":
        raise ValueError("Invalid master disk format.")

    if result.get("sha256") != metadata["template_sha256"]:
        raise ValueError("Unexpected master digest.")

    return result


def register_template(os_id):

    metadata = get_expected_metadata(os_id)

    verification = check_master(os_id)

    destination = get_registry_path(os_id)

    if destination.exists():
        raise FileExistsError(
            "Template already registered."
        )

    record = {
        "schema_version": 1,
        "os_id": os_id,
        "version": metadata["verified_version"],
        "architecture": metadata["architecture"],
        "template_reference": metadata["template_reference"],
        "format": verification["format"],
        "sha256": verification["sha256"],
        "virtual_size": verification["virtual_size"],
        "integrity_verified": True,
        "read_only": True,
        "registered_at": datetime.now(
            timezone.utc
        ).isoformat(),
        "status": "development_registered",
        "approved_for_deployment": False
    }

    temporary_path = None

    try:

        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=REGISTRY_DIR,
            delete=False
        ) as file:

            temporary_path = Path(file.name)

            json.dump(record, file, indent=2)

            file.flush()
            os.fsync(file.fileno())

        temporary_path.chmod(0o400)

        os.link(temporary_path, destination)

    finally:

        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)

    return record


def load_registered_template(os_id):

    path = get_registry_path(os_id)

    if not path.is_file():
        raise FileNotFoundError(
            "Template is not registered."
        )

    record_mode = stat.S_IMODE(path.stat().st_mode)

    if record_mode != 0o400:
        raise ValueError("Registry permissions are insecure.")

    with path.open("r", encoding="utf-8") as file:
        record = json.load(file)

    metadata = get_expected_metadata(os_id)

    if record.get("schema_version") != 1:
        raise ValueError("Unsupported registry schema.")

    if record.get("os_id") != os_id:
        raise ValueError("Registry identity mismatch.")

    if record.get("template_reference") != metadata["template_reference"]:
        raise ValueError("Registry template reference mismatch.")

    if record.get("sha256") != metadata["template_sha256"]:
        raise ValueError("Registry checksum mismatch.")

    if record.get("version") != metadata["verified_version"]:
        raise ValueError("Registry version mismatch.")

    if record.get("architecture") != metadata["architecture"]:
        raise ValueError("Registry architecture mismatch.")

    if record.get("format") != "qcow2":
        raise ValueError("Invalid registry disk format.")

    if record.get("status") != "development_registered":
        raise ValueError("Invalid registration status.")

    if record.get("approved_for_deployment") is not False:
        raise ValueError("Production approval is disabled.")

    if record.get("integrity_verified") is not True:
        raise ValueError("Unverified registry entry.")

    if record.get("read_only") is not True:
        raise ValueError("Unprotected registry entry.")

    verification = check_master(os_id)

    if record.get("virtual_size") != verification["virtual_size"]:
        raise ValueError("Registry disk capacity mismatch.")

    return record


def get_registry_status():

    from provisioning.catalog_manager import list_templates

    records = []

    for template in list_templates():

        os_id = template["os_id"]

        if template.get("verification_status") != "locally_verified":
            continue

        try:

            record = load_registered_template(os_id)

            records.append({
                "os_id": os_id,
                "status": record["status"],
                "registered": True,
                "approved_for_deployment": False
            })

        except FileNotFoundError:

            records.append({
                "os_id": os_id,
                "status": "missing",
                "registered": False,
                "approved_for_deployment": False
            })

        except (
            ValueError,
            OSError
        ):

            records.append({
                "os_id": os_id,
                "status": "verification_failed",
                "registered": False,
                "approved_for_deployment": False
            })

    return {
        "templates": records,
        "registered_count": sum(
            row["registered"] for row in records
        ),
        "production_ready": False
    }
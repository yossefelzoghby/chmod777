
import json
import os
import re
import tempfile

from datetime import datetime, timezone

from provisioning.catalog_manager import get_template
from provisioning.image_manager import (
    STORAGE_ROOT,
    initialize_storage,
    validate_source_url,
    verify_image
)


MANIFESTS_DIR = STORAGE_ROOT / "manifests"


def initialize_manifests():
    initialize_storage()

    if MANIFESTS_DIR.is_symlink():
        raise ValueError("Symbolic links are not allowed.")

    MANIFESTS_DIR.mkdir(mode=0o700, exist_ok=True)
    MANIFESTS_DIR.chmod(0o700)

    return MANIFESTS_DIR


def get_manifest_path(os_id):
    get_template(os_id)

    if not re.fullmatch(r"[a-z0-9-]+", os_id):
        raise ValueError("Invalid OS identifier.")

    initialize_manifests()

    path = MANIFESTS_DIR / f"{os_id}.json"

    if path.is_symlink():
        raise ValueError("Symbolic links are not allowed.")

    return path


def save_manifest(
    os_id,
    filename,
    source_url,
    expected_checksum,
    version,
    license_info,
    verification_method
):
    validate_source_url(os_id, source_url)

    for value in (
        version,
        license_info,
        verification_method
    ):
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Missing verification metadata.")

    if "?" in source_url:
        raise ValueError("URL query parameters cannot be stored.")

    verification = verify_image(
        filename,
        expected_checksum
    )

    if not verification["verified"]:
        raise ValueError("Cannot register an unverified image.")

    manifest = {
        "schema_version": 1,
        "os_id": os_id,
        "filename": filename,
        "source_url": source_url,
        "version": version,
        "license": license_info,
        "architecture": "x86_64",
        "sha256": verification["actual_checksum"],
        "size_bytes": verification["size_bytes"],
        "integrity_verified": True,
        "authenticity_verified": False,
        "verification_method": verification_method,
        "verified_at": datetime.now(
            timezone.utc
        ).isoformat(),
        "approved_for_deployment": False
    }

    path = get_manifest_path(os_id)
    temporary_path = None

    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=MANIFESTS_DIR,
            delete=False
        ) as file:
            temporary_path = file.name

            json.dump(manifest, file, indent=2)

        os.chmod(temporary_path, 0o600)
        os.replace(temporary_path, path)

    finally:
        if temporary_path and os.path.exists(temporary_path):
            os.unlink(temporary_path)

    return manifest


def load_manifest(os_id):
    path = get_manifest_path(os_id)

    if not path.is_file():
        raise FileNotFoundError("Manifest not found.")

    with path.open("r", encoding="utf-8") as file:
        manifest = json.load(file)

    if manifest.get("os_id") != os_id:
        raise ValueError("Manifest OS identifier mismatch.")

    return manifest


def verify_manifest(os_id):
    manifest = load_manifest(os_id)

    validate_source_url(
        os_id,
        manifest["source_url"]
    )

    result = verify_image(
        manifest["filename"],
        manifest["sha256"]
    )

    return {
        "os_id": os_id,
        "integrity_verified": result["verified"],
        "authenticity_verified": manifest.get(
            "authenticity_verified", False
        ),
        "approved_for_deployment": (
            result["verified"]
            and manifest.get("authenticity_verified") is True
            and manifest.get("approved_for_deployment") is True
        )
    }

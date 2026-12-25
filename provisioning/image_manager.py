import os
import ssl
import tempfile
import uuid
from urllib.request import (
    Request,
    build_opener,
    HTTPRedirectHandler,
    HTTPSHandler,
    ProxyHandler
)

import json
from urllib.parse import urlsplit
import hashlib
import hmac
import re
from pathlib import Path
from datetime import datetime, timezone


STORAGE_ROOT = Path.home() / "chmod777_storage"
IMAGES_DIR = STORAGE_ROOT / "images"
TEMPLATES_DIR = STORAGE_ROOT / "templates"
INSTANCES_DIR = STORAGE_ROOT / "instances"
QUARANTINE_DIR = STORAGE_ROOT / "quarantine"


def initialize_storage():
    """Create private storage directories outside Git."""

    directories = [
        STORAGE_ROOT,
        IMAGES_DIR,
        TEMPLATES_DIR,
        INSTANCES_DIR,
        QUARANTINE_DIR
    ]

    for directory in directories:
        if directory.is_symlink():
            raise ValueError("Symbolic links are not allowed.")

        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        directory.chmod(0o700)

    return STORAGE_ROOT


def get_safe_image_path(filename):
    """Reject unsafe filenames and paths."""

    if not isinstance(filename, str):
        raise ValueError("Filename must be a string.")

    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", filename):
        raise ValueError("Invalid image filename.")

    if ".." in filename:
        raise ValueError("Path traversal is not allowed.")

    path = IMAGES_DIR / filename

    if path.is_symlink():
        raise ValueError("Symbolic links are not allowed.")

    if not path.resolve().is_relative_to(IMAGES_DIR.resolve()):
        raise ValueError("Image path is outside approved storage.")

    return path


def calculate_sha256(file_path):
    """Calculate a file's SHA-256 checksum."""

    sha256 = hashlib.sha256()

    with Path(file_path).open("rb") as file:
        while chunk := file.read(1024 * 1024):
            sha256.update(chunk)

    return sha256.hexdigest()


def verify_image(filename, expected_checksum):
    """Compare an image against an approved SHA-256 digest."""

    if not isinstance(expected_checksum, str):
        raise ValueError("Invalid SHA-256 checksum.")

    if not re.fullmatch(r"[a-fA-F0-9]{64}", expected_checksum):
        raise ValueError("Invalid SHA-256 checksum.")

    image_path = get_safe_image_path(filename)

    if not image_path.is_file():
        raise FileNotFoundError("Image does not exist.")

    actual_checksum = calculate_sha256(image_path)

    verified = hmac.compare_digest(
        actual_checksum,
        expected_checksum.lower()
    )

    return {
        "filename": filename,
        "expected_checksum": expected_checksum.lower(),
        "actual_checksum": actual_checksum,
        "verified": verified,
        "size_bytes": image_path.stat().st_size,
        "verified_at": datetime.now(timezone.utc).isoformat()
    }

TRUSTED_SOURCES_PATH = (
    Path(__file__).resolve().parent / "trusted_sources.json"
)


def load_trusted_sources():
    """Load approved operating system source domains."""

    with TRUSTED_SOURCES_PATH.open("r", encoding="utf-8") as file:
        return json.load(file)["sources"]


def validate_source_url(os_id, url):
    """Validate an image acquisition URL."""

    sources = load_trusted_sources()

    if os_id not in sources:
        raise ValueError("Unknown operating system.")

    if not isinstance(url, str) or not url:
        raise ValueError("Invalid source URL.")

    if any(ord(char) <= 32 or ord(char) == 127 for char in url):
        raise ValueError("Invalid URL characters.")

    if "\\" in url:
        raise ValueError("Invalid URL separator.")

    parsed = urlsplit(url)

    if parsed.scheme != "https":
        raise ValueError("Only HTTPS sources are allowed.")

    if parsed.username is not None or parsed.password is not None:
        raise ValueError("URL credentials are not allowed.")

    if parsed.port not in (None, 443):
        raise ValueError("Unapproved source port.")

    if parsed.hostname not in sources[os_id]:
        raise ValueError("Untrusted image source.")

    if parsed.fragment:
        raise ValueError("URL fragments are not allowed.")

    return True


MAX_DOWNLOAD_BYTES = 20 * 1024 ** 3


class SafeRedirectHandler(HTTPRedirectHandler):

    def __init__(self, os_id):
        self.os_id = os_id

    def redirect_request(
        self, req, fp, code, msg, headers, newurl
    ):
        validate_source_url(self.os_id, newurl)

        return super().redirect_request(
            req, fp, code, msg, headers, newurl
        )


def quarantine_image(file_path):
    """Move an unverified image into quarantine."""

    initialize_storage()

    path = Path(file_path)

    if path.is_symlink() or not path.is_file():
        raise ValueError("Invalid quarantine file.")

    if path.parent.resolve() != IMAGES_DIR.resolve():
        raise ValueError("File is outside image storage.")

    destination = QUARANTINE_DIR / (
        f"{uuid.uuid4().hex}-{path.name}"
    )

    path.chmod(0o600)
    path.rename(destination)

    return destination


def download_image(
    os_id,
    url,
    filename,
    expected_checksum
):
    """Download and verify an administrator-approved image."""

    initialize_storage()
    validate_source_url(os_id, url)

    if not isinstance(expected_checksum, str):
        raise ValueError("Invalid checksum.")

    if not re.fullmatch(
        r"[a-fA-F0-9]{64}", expected_checksum
    ):
        raise ValueError("Invalid SHA-256 checksum.")

    destination = get_safe_image_path(filename)

    if destination.exists():
        raise FileExistsError("Image already exists.")

    opener = build_opener(
        ProxyHandler({}),
        HTTPSHandler(context=ssl.create_default_context()),
        SafeRedirectHandler(os_id)
    )

    request = Request(
        url,
        headers={"User-Agent": "chmod777-provisioning/1.0"}
    )

    temporary_path = None
    downloaded_bytes = 0

    try:
        with opener.open(request, timeout=60) as response:

            validate_source_url(os_id, response.geturl())

            with tempfile.NamedTemporaryFile(
                prefix="download-",
                suffix=".part",
                dir=IMAGES_DIR,
                delete=False
            ) as temporary_file:

                temporary_path = Path(temporary_file.name)

                while chunk := response.read(1024 * 1024):

                    downloaded_bytes += len(chunk)

                    if downloaded_bytes > MAX_DOWNLOAD_BYTES:
                        raise ValueError(
                            "Download size limit exceeded."
                        )

                    temporary_file.write(chunk)

        actual_checksum = calculate_sha256(temporary_path)

        if not hmac.compare_digest(
            actual_checksum,
            expected_checksum.lower()
        ):
            quarantine_image(temporary_path)

            raise ValueError(
                "Checksum mismatch. Image quarantined."
            )

        temporary_path.chmod(0o400)

        os.link(temporary_path, destination)
        temporary_path.unlink()

        return {
            "os_id": os_id,
            "filename": filename,
            "source_url": urlsplit(url)._replace(
                query="", fragment=""
            ).geturl(),
            "sha256": actual_checksum,
            "size_bytes": downloaded_bytes,
            "verified": True,
            "acquired_at": datetime.now(
                timezone.utc
            ).isoformat()
        }

    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)

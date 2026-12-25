"""Register and verify development master images."""

import argparse
import json
import stat
from pathlib import Path

from provisioning.template_importer import import_template
from provisioning.template_registry import load_registered_template
from provisioning.template_manager import TEMPLATES_DIR


CATALOG_PATH = (
    Path(__file__).resolve().parents[1] / "os_catalog.json"
)


def included_systems():

    catalog = json.loads(CATALOG_PATH.read_text())

    return {
        entry["os_id"]
        for entry in catalog["templates"]
        if entry.get("scope_status") == "included"
    }


def main():

    parser = argparse.ArgumentParser(
        description="Secure development master registration"
    )

    mode = parser.add_mutually_exclusive_group(required=True)

    mode.add_argument(
        "--source-dir",
        type=Path,
        help="Directory containing master QCOW2 images"
    )

    mode.add_argument(
        "--verify-only",
        action="store_true",
        help="Verify existing registered master images"
    )

    parser.add_argument(
        "--os-id",
        nargs="+",
        required=True,
        help="Operating systems to register or verify"
    )

    args = parser.parse_args()

    allowed = included_systems()

    if len(args.os_id) != len(set(args.os_id)):
        parser.error("Duplicate OS identifiers")

    for os_id in args.os_id:

        if os_id not in allowed:
            parser.error(f"Unsupported or excluded OS: {os_id}")

    source_dir = args.source_dir
    templates_dir = Path(TEMPLATES_DIR)

    if source_dir is not None:

        if source_dir.is_symlink() or not source_dir.is_dir():
            parser.error("Invalid source directory")

        source_dir = source_dir.resolve()

    pending = []

    print("===== MASTER REGISTRATION PREFLIGHT =====")

    for os_id in args.os_id:

        destination = templates_dir / f"{os_id}.qcow2"

        if destination.is_symlink():
            raise RuntimeError(
                f"Symbolic destination rejected: {os_id}"
            )

        if destination.exists():

            load_registered_template(os_id)

            print(f"PASS: {os_id} already registered")

            continue

        if args.verify_only:
            raise RuntimeError(
                f"Master not registered: {os_id}"
            )

        source = source_dir / f"{os_id}.qcow2"

        if source.is_symlink() or not source.is_file():
            raise RuntimeError(
                f"Missing or invalid source: {os_id}"
            )

        if not stat.S_ISREG(source.stat().st_mode):
            raise RuntimeError(
                f"Invalid source file type: {os_id}"
            )

        pending.append((os_id, source))

        print(f"PASS: {os_id} source available")

    if pending:

        print("===== SECURE MASTER IMPORT =====")

        for os_id, source in pending:

            import_template(os_id, source)

            print(f"PASS: {os_id} imported")

    print("===== FINAL REGISTRY VERIFICATION =====")

    for os_id in args.os_id:

        load_registered_template(os_id)

        print(f"PASS: {os_id} registered and verified")

    print(f"Verified masters: {len(args.os_id)}")
    print("Production deployment remains disabled")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

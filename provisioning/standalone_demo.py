
import argparse
import json
import uuid

from pathlib import Path
from subprocess import SubprocessError

from provisioning.integration_adapter import (
    ProvisioningAdapter,
    list_public_templates
)

from provisioning.catalog_manager import get_template


def show_catalog():

    templates = list_public_templates()

    print("===== CHMOD777 OS CATALOG =====")

    for template in templates:

        status = (
            "EXCLUDED"
            if template["excluded"]
            else template["verification_status"]
        )

        print(
            f"{template['id']:30} "
            f"{template['version']:15} "
            f"{status}"
        )

    print()
    print(f"Total configurations: {len(templates)}")
    print(
        "Included configurations:",
        sum(not t["excluded"] for t in templates)
    )
    print(
        "Excluded configurations:",
        sum(t["excluded"] for t in templates)
    )

    print(
        "Locally verified:",
        sum(
            t["verification_status"] == "locally_verified"
            for t in templates
        )
    )

    print(
        "Production available:",
        sum(t["available"] for t in templates)
    )

    return 0


def verify_master(os_id):

    adapter = ProvisioningAdapter()

    print(f"===== VERIFYING TEMPLATE: {os_id} =====")

    if not adapter.validate_development_template(os_id):

        print("FAIL: Template is not registered or valid.")

        return 1

    print("PASS: Registered master verified")
    print("Production deployment remains disabled")

    return 0


def prepare_demo(public_key_path):

    adapter = ProvisioningAdapter()

    os_id = "ubuntu"

    if not adapter.validate_development_template(os_id):

        print("FAIL: Ubuntu master must be registered first.")

        return 1

    public_key = Path(
        public_key_path
    ).expanduser().read_text(
        encoding="utf-8"
    ).strip()

    vm_id = str(uuid.uuid4())
    owner_id = str(uuid.uuid4())

    template = get_template(os_id)

    identity = {
        "hostname": f"demo-{vm_id[:8]}",
        "username": "demouser",
        "ssh_public_key": public_key
    }

    trusted_context = {
        "owner_id": owner_id,
        "resources": template["resources"].copy()
    }

    print("===== PREPARING DEMO INSTANCE =====")

    result = adapter.prepare_development_instance(
        vm_id=vm_id,
        os_id=os_id,
        identity_config=identity,
        trusted_context=trusted_context
    )

    if (
        result.get("status") != "prepared"
        or result.get("test_only") is not True
        or result.get("approved_for_deployment") is not False
    ):

        raise RuntimeError("Unexpected provisioning result.")

    report = {
        "vm_id": vm_id,
        "os_id": os_id,
        "hostname": identity["hostname"],
        "status": result["status"],
        "resources": trusted_context["resources"],
        "test_only": True,
        "approved_for_deployment": False
    }

    print(json.dumps(report, indent=2))

    print("PASS: Demo instance artifacts prepared")
    print("NOTICE: The virtual machine has not been started.")
    print("NOTICE: Development artifacts retained for testing.")

    return 0


def main(argv=None):

    parser = argparse.ArgumentParser(
        description="CHMOD777 standalone provisioning demonstration"
    )

    modes = parser.add_mutually_exclusive_group()

    modes.add_argument(
        "--catalog",
        action="store_true",
        help="Display the operating system catalog"
    )

    modes.add_argument(
        "--verify",
        metavar="OS_ID",
        help="Verify a registered master template"
    )

    modes.add_argument(
        "--prepare",
        action="store_true",
        help="Prepare an Ubuntu development instance"
    )

    parser.add_argument(
        "--ssh-public-key",
        metavar="PATH",
        help="Path to the SSH public key for the demo instance"
    )

    args = parser.parse_args(argv)

    if args.prepare and not args.ssh_public_key:

        parser.error("--prepare requires --ssh-public-key")

    if args.ssh_public_key and not args.prepare:

        parser.error("--ssh-public-key requires --prepare")

    try:

        if args.verify:

            return verify_master(args.verify)

        if args.prepare:

            return prepare_demo(args.ssh_public_key)

        return show_catalog()

    except (
        ValueError,
        OSError,
        RuntimeError,
        SubprocessError
    ) as error:

        print(f"FAIL: {type(error).__name__}")

        return 1


if __name__ == "__main__":

    raise SystemExit(main())

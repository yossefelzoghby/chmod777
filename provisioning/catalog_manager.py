
import json
from pathlib import Path
from copy import deepcopy


CATALOG_PATH = Path(__file__).resolve().parent / "os_catalog.json"


def load_catalog():
    """Load the operating system catalog."""

    with CATALOG_PATH.open("r", encoding="utf-8") as file:
        return json.load(file)


def list_templates(available_only=False):
    """Return the operating system configurations."""

    templates = load_catalog()["templates"]

    if available_only:
        templates = [
            template for template in templates
            if template.get("available") is True
        ]

    return deepcopy(templates)


def get_template(os_id):
    """Return a specific operating system configuration."""

    for template in list_templates():
        if template["os_id"] == os_id:
            return template

    raise ValueError(f"Unknown operating system: {os_id}")


def is_available(os_id):
    """Check whether a template is available."""

    template = get_template(os_id)

    return template.get("available") is True


def validate_profile(os_id, config):
    """Validate the requested VM resources."""

    template = get_template(os_id)
    resources = template["resources"]

    errors = []

    for field in ("vcpu", "ram_mib", "disk_gib"):

        value = config.get(field)
        minimum = resources[field]

        if type(value) is not int or value <= 0:
            errors.append(
                f"{field} must be a positive integer."
            )
            continue

        if value < minimum:
            errors.append(
                f"{field} must be at least {minimum}."
            )

    return {
        "valid": len(errors) == 0,
        "os_id": os_id,
        "errors": errors
    }


from copy import deepcopy
from subprocess import SubprocessError

from provisioning.catalog_manager import list_templates
from provisioning.provisioning_manager import prepare_instance
from provisioning.template_registry import load_registered_template


EXCLUDED_SYSTEMS = frozenset({
    "windows-server-2022-desktop",
    "windows-server-2022-core"
})


# Backward compatibility for existing integrations.
DEFERRED_SYSTEMS = EXCLUDED_SYSTEMS


def list_public_templates(*, include_excluded=True):
    """Return catalog metadata suitable for the backend."""

    if type(include_excluded) is not bool:
        raise ValueError("Invalid catalog scope option.")

    result = []

    for template in list_templates():

        os_id = template["os_id"]
        excluded = os_id in EXCLUDED_SYSTEMS

        if excluded and not include_excluded:
            continue

        access = template.get("local_access_verification", {})

        result.append({
            "id": os_id,
            "name": template["name"],
            "family": template["family"],
            "version": template["version"],
            "edition": template["edition"],
            "description": template.get("description"),
            "architecture": template.get(
                "architecture", "x86_64"
            ),
            "resources": deepcopy(template["resources"]),
            "minimum_resources": deepcopy(
                template.get(
                    "minimum_resources",
                    template["resources"]
                )
            ),
            "recommended_resources": deepcopy(
                template.get(
                    "recommended_resources",
                    template["resources"]
                )
            ),
            "firmware": template["firmware"],
            "firmware_verification": template.get(
                "firmware_verification", "unverified"
            ),
            "tpm": template["tpm"],
            "secure_boot": template["secure_boot"],
            "desktop": template["desktop"],
            "provisioning_method": template[
                "provisioning_method"
            ],
            "verification_status": template.get(
                "verification_status", "pending"
            ),
            "scope_status": (
                "excluded" if excluded else "included"
            ),
            "excluded": excluded,
            "deferred": excluded,
            "support_status": template.get(
                "support_status", "unverified"
            ),
            "disk_model": template.get("disk_model"),
            "network_model": template.get("network_model"),
            "hardware_profile_status": template.get(
                "hardware_profile_status", "unverified"
            ),
            "logo_reference": template.get("logo_reference"),
            "support_end": template.get("support_end"),
            "support_source": template.get("support_source"),
            "support_policy_notes": template.get(
                "support_policy_notes"
            ),
            "support_reviewed_at": template.get(
                "support_reviewed_at"
            ),
            "security_patch_status": template.get(
                "security_patch_status", "unverified"
            ),
            "locally_tested_firmware": template.get(
                "locally_tested_firmware"
            ),
            "last_tested_date": template.get(
                "last_tested_date"
            ),
            "verification_date_status": template.get(
                "verification_date_status", "unverified"
            ),
            "configured_access_methods": {
                "ssh": bool(template["ssh"]) and not excluded,
                "vnc": bool(template["vnc"]) and not excluded
            },
            "local_access_verification": {
                method: (
                    "not_applicable"
                    if excluded
                    else access.get(method, "unverified")
                )
                for method in ("ssh", "vnc")
            },
            "production_access_verified": False,
            "approved_for_deployment": False,
            "available": False
        })

    return result


class ProvisioningAdapter:
    """Development integration boundary for trusted workers."""

    def validate_template(self, template: str) -> bool:
        """Production deployment remains disabled."""

        return False

    def validate_development_template(self, os_id: str) -> bool:
        """Check whether a registered master is usable for testing."""

        if not isinstance(os_id, str):
            return False

        if os_id in DEFERRED_SYSTEMS:
            return False

        try:
            load_registered_template(os_id)

        except (
            ValueError,
            OSError,
            RuntimeError,
            SubprocessError
        ):
            return False

        return True

    def prepare_development_instance(
        self,
        vm_id,
        os_id,
        identity_config,
        trusted_context,
        *,
        credential_sink=None
    ):
        """Prepare artifacts for an authorized development worker."""

        if os_id in DEFERRED_SYSTEMS:
            raise ValueError("Operating system is deferred.")

        return prepare_instance(
            vm_id=vm_id,
            os_id=os_id,
            identity_config=identity_config,
            trusted_context=trusted_context,
            development=True,
            credential_sink=credential_sink
        )

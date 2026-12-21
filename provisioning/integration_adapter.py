
from copy import deepcopy
from subprocess import SubprocessError

from provisioning.catalog_manager import list_templates
from provisioning.provisioning_manager import prepare_instance
from provisioning.template_registry import load_registered_template


DEFERRED_SYSTEMS = frozenset({
    "windows-11",
    "windows-server-2022-desktop",
    "windows-server-2022-core"
})


def list_public_templates():
    """Return catalog metadata suitable for the backend."""

    result = []

    for template in list_templates():

        os_id = template["os_id"]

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
            "deferred": os_id in DEFERRED_SYSTEMS,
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

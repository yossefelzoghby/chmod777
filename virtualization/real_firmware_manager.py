from .real_domain_security import (
    parse_domain,
    check_attachment,
    check_firmware,
)

from .validators import VMError


class RealFirmwareManager:
    """Internal worker; never accepts firmware paths from API clients."""

    def __init__(self, hypervisor, disks):
        self.hypervisor = hypervisor
        self.disks = disks

    def capture(self, vm, profile):
        domain = self.hypervisor.get_domain(
            vm["vm_id"]
        )

        if domain.isActive():
            raise VMError(
                "INVALID_STATE",
                "Firmware capture requires inactive VM.",
            )

        xml = domain.XMLDesc(
            self.hypervisor.libvirt.VIR_DOMAIN_XML_INACTIVE
        )

        minimal = {
            key: profile.get(key, default)
            for key, default in (
                ("firmware", "bios"),
                ("secure_boot", False),
                ("tpm", False),
                ("disk_bus", "virtio"),
                ("network_model", "virtio"),
                ("filename", None),
            )
        }

        self._validate(
            vm,
            xml,
            minimal,
        )

        return {
            "xml": xml,
            "profile": minimal,
        }

    def _validate(self, vm, xml, profile):
        path = self.disks.get_internal_path(
            vm["disk"],
            vm["owner_id"],
        )

        root = parse_domain(
            xml,
            vm["vm_id"],
        )

        check_attachment(
            root,
            vm["vm_id"],
            path,
            vm["network_ref"],
            vm["mac"],
            vm["vnc"],
        )

        check_firmware(root, profile)

        return path

    @staticmethod
    def _nvram_reference(root):
        nvram = root.find("./os/nvram")

        if nvram is None:
            return None

        source = nvram.find("source")

        return (
            source.get("file")
            if source is not None
            else nvram.text
        )

    def release(self, vm):

        # Re-register only the saved, verified,
        # inactive configuration.
        # Never start it.

        snapshot = vm.get("retained_firmware")

        if not snapshot:
            raise VMError(
                "FIRMWARE_RECOVERY_REQUIRED",
                "Verified firmware snapshot unavailable.",
            )

        profile = snapshot["profile"]
        xml = snapshot["xml"]

        path = self._validate(
            vm,
            xml,
            profile,
        )

        try:
            domain = self.hypervisor.get_domain(
                vm["vm_id"]
            )

        except VMError as exc:

            if exc.code != "NOT_FOUND":
                raise

            connection = self.hypervisor._connect()

            try:
                connection.lookupByName(
                    f'vm-{vm["vm_id"]}'
                )

            except self.hypervisor.libvirt.libvirtError as error:

                if (
                    error.get_error_code()
                    != self.hypervisor.libvirt.VIR_ERR_NO_DOMAIN
                ):
                    raise VMError(
                        "FIRMWARE_RECOVERY_REQUIRED",
                        "Domain inventory unavailable.",
                    ) from None

            else:
                raise VMError(
                    "DOMAIN_CONFLICT",
                    "Domain name already exists.",
                )

            self.hypervisor.assert_disk_unused(path)

            if (
                self.hypervisor.create(
                    vm["vm_id"],
                    xml,
                ) != "stopped"
            ):
                raise VMError(
                    "FIRMWARE_RECOVERY_REQUIRED",
                    "Inactive definition not confirmed.",
                )

            domain = self.hypervisor.get_domain(
                vm["vm_id"]
            )

        if (
            domain.isActive()
            or self.hypervisor.get_state(vm["vm_id"]) != "stopped"
        ):
            raise VMError(
                "FIRMWARE_RECOVERY_REQUIRED",
                "Firmware domain must be inactive.",
            )

        self.hypervisor.verify_configuration(
            vm["vm_id"],
            path,
            vm["network_ref"],
            vm["mac"],
            vm["vnc"],
            profile,
        )

        live = parse_domain(
            domain.XMLDesc(
                self.hypervisor.libvirt.VIR_DOMAIN_XML_INACTIVE
            ),
            vm["vm_id"],
        )

        saved = parse_domain(
            xml,
            vm["vm_id"],
        )

        if (
            self._nvram_reference(live)
            != self._nvram_reference(saved)
        ):
            raise VMError(
                "CONFIG_MISMATCH",
                "NVRAM reference changed.",
            )

        actual = self.hypervisor.get_configuration(
            vm["vm_id"]
        )

        if any(
            actual[key] != vm[key]
            for key in ("vcpu", "ram_mib")
        ):
            raise VMError(
                "CONFIG_MISMATCH",
                "Firmware domain configuration changed.",
            )

        self.hypervisor.assert_disk_unused(
            path,
            allow_inactive_vm=vm["vm_id"],
        )

        if (
            self.hypervisor.transition(
                vm["vm_id"],
                "delete",
                retain_firmware=False,
            ) != "deleted"
        ):
            raise VMError(
                "FIRMWARE_RECOVERY_REQUIRED",
                "Firmware removal not confirmed.",
            )
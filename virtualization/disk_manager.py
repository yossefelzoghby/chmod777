from .validators import VMError, validate_integer, validate_uuid


class DiskManager:

    def create_overlay(self, vm_id, owner_id, template_id, disk_gib):
        vm_id = validate_uuid(vm_id)
        owner_id = validate_uuid(owner_id)

        validate_integer(disk_gib, 5, 2048, "disk")

        return {
            "disk_id": vm_id,
            "owner_id": owner_id,
            "template_id": template_id,
            "format": "qcow2",
            "virtual_size_gib": disk_gib,
            "physical_size_bytes": None,
            "allocated": True,
            "simulated": True,
        }

    def inspect_disk(self, disk, owner_id):
        if disk["owner_id"] != validate_uuid(owner_id):
            raise VMError(
                "FORBIDDEN",
                "Disk ownership mismatch.",
            )

        return dict(disk)

    def resize_disk(self, disk, owner_id, new_size):
        self.inspect_disk(disk, owner_id)

        validate_integer(new_size, 5, 2048, "disk")

        if not disk["allocated"]:
            raise VMError(
                "DISK_MISSING",
                "Disk is not allocated.",
            )

        if new_size < disk["virtual_size_gib"]:
            raise VMError(
                "DISK_SHRINK_FORBIDDEN",
                "Disk shrinking is not supported.",
            )

        disk["virtual_size_gib"] = new_size

        return disk

    def delete_disk(self, disk, owner_id):
        self.inspect_disk(disk, owner_id)

        disk["allocated"] = False

        return disk

    def delete_base_image(self, template_id):
        raise VMError(
            "PROTECTED_TEMPLATE",
            "Base images cannot be deleted by this engine.",
        )
import re
import xml.etree.ElementTree as ET

from pathlib import Path

from .domain_builder import build_domain_xml

from .real_domain_security import (
    parse_domain,
    check_attachment,
    check_firmware,
)

from .validators import (
    VMError,
    validate_uuid,
    validate_integer,
)


def build_real_domain_xml(
    vm,
    disk_path,
    network_ref,
    profile,
):
    vm_id = validate_uuid(vm["vm_id"])

    validate_integer(vm["vcpu"], 1, 64, "vCPU")
    validate_integer(vm["ram_mib"], 512, 262144, "RAM")

    path = Path(disk_path)

    if (
        not path.is_absolute()
        or path.suffix != ".qcow2"
        or not path.is_file()
        or path.resolve() != path
    ):
        raise VMError(
            "INVALID_DISK_PATH",
            "Invalid virtual disk reference.",
        )

    if (
        not isinstance(network_ref, str)
        or not re.fullmatch(
            r"[A-Za-z0-9_.-]{1,100}",
            network_ref,
        )
    ):
        raise VMError(
            "INVALID_NETWORK",
            "Invalid approved network reference.",
        )

    firmware = profile.get("firmware", "bios")
    disk_bus = profile.get("disk_bus", "virtio")
    network_model = profile.get("network_model", "virtio")

    secure_boot = profile.get("secure_boot", False)
    tpm = profile.get("tpm", False)

    if firmware not in {"bios", "uefi"}:
        raise VMError(
            "INVALID_FIRMWARE",
            "Unsupported firmware.",
        )

    if disk_bus not in {"virtio", "sata"}:
        raise VMError(
            "INVALID_DISK_BUS",
            "Unsupported disk controller.",
        )

    if network_model not in {
        "virtio",
        "e1000",
        "e1000e",
    }:
        raise VMError(
            "INVALID_NETWORK_MODEL",
            "Unsupported network adapter.",
        )

    if type(secure_boot) is not bool or type(tpm) is not bool:
        raise VMError(
            "INVALID_PROFILE",
            "Invalid firmware profile.",
        )

    if secure_boot and firmware != "uefi":
        raise VMError(
            "INVALID_PROFILE",
            "Secure Boot requires UEFI.",
        )

    if vm["os_id"] == "windows-11":
        if not (
            firmware == "uefi"
            and secure_boot
            and tpm
        ):
            raise VMError(
                "WINDOWS11_REQUIREMENTS",
                "Windows 11 requires UEFI, Secure Boot and TPM.",
            )

    config = dict(vm)

    config.update({
        "firmware": firmware,
        "secure_boot": secure_boot,
        "tpm": tpm,
        "network_ref": network_ref,
    })

    root = ET.fromstring(build_domain_xml(config))

    devices = root.find("devices")

    disk = devices.find("disk")

    disk.find("source").set("file", str(path))

    target = disk.find("target")

    target.set("bus", disk_bus)

    target.set(
        "dev",
        "vda" if disk_bus == "virtio" else "sda",
    )

    interface = devices.find("interface")

    interface.find("model").set(
        "type",
        network_model,
    )

    if disk_bus == "sata":
        ET.SubElement(
            devices,
            "controller",
            {
                "type": "sata",
                "index": "0",
            },
        )

    clock_offset = (
        "localtime"
        if vm["os_id"].startswith("windows")
        else "utc"
    )

    ET.SubElement(
        root,
        "clock",
        {
            "offset": clock_offset,
        },
    )

    balloon = ET.SubElement(
        devices,
        "memballoon",
        {
            "model": "virtio",
        },
    )

    ET.SubElement(
        balloon,
        "stats",
        {
            "period": "10",
        },
    )

    ET.SubElement(
        devices,
        "rng",
        {
            "model": "virtio",
        },
    )

    rng = devices.find("rng")

    ET.SubElement(
        rng,
        "backend",
        {
            "model": "random",
        },
    ).text = "/dev/urandom"

    ET.SubElement(
        root,
        "seclabel",
        {
            "type": "dynamic",
            "model": "apparmor",
            "relabel": "yes",
        },
    )

    xml = ET.tostring(
        root,
        encoding="unicode",
    )

    checked = parse_domain(xml, vm_id)

    check_attachment(
        checked,
        vm_id,
        path,
        network_ref,
        vm["mac"],
        vm["vnc"],
    )

    check_firmware(checked, profile)

    return xml
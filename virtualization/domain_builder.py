import hashlib
import xml.etree.ElementTree as ET

from .validators import validate_uuid


def generate_mac(vm_id):
    value = hashlib.sha256(vm_id.encode()).digest()

    return (
        f"52:54:00:{value[0]:02x}:"
        f"{value[1]:02x}:{value[2]:02x}"
    )


def build_domain_xml(vm):
    vm_id = validate_uuid(vm["vm_id"])

    domain = ET.Element("domain", {"type": "kvm"})

    ET.SubElement(domain, "name").text = f"vm-{vm_id}"
    ET.SubElement(domain, "uuid").text = vm_id

    ET.SubElement(
        domain, "memory", {"unit": "MiB"}
    ).text = str(vm["ram_mib"])

    ET.SubElement(
        domain, "currentMemory", {"unit": "MiB"}
    ).text = str(vm["ram_mib"])

    ET.SubElement(domain, "vcpu").text = str(vm["vcpu"])

    os_attributes = {}

    if vm["firmware"] == "uefi":
        os_attributes["firmware"] = "efi"

    os_node = ET.SubElement(domain, "os", os_attributes)

    ET.SubElement(
        os_node,
        "type",
        {"arch": "x86_64", "machine": "q35"},
    ).text = "hvm"

    ET.SubElement(os_node, "boot", {"dev": "hd"})

    if vm["firmware"] == "uefi":
        firmware = ET.SubElement(os_node, "firmware")

        ET.SubElement(
            firmware,
            "feature",
            {
                "enabled": "yes" if vm["secure_boot"] else "no",
                "name": "secure-boot",
            },
        )

        if vm["secure_boot"]:
            ET.SubElement(
                firmware,
                "feature",
                {"enabled": "yes", "name": "enrolled-keys"},
            )

    features = ET.SubElement(domain, "features")
    ET.SubElement(features, "acpi")
    ET.SubElement(features, "apic")

    ET.SubElement(
        domain, "cpu", {"mode": "host-passthrough"}
    )

    ET.SubElement(domain, "on_poweroff").text = "destroy"
    ET.SubElement(domain, "on_reboot").text = "restart"
    ET.SubElement(domain, "on_crash").text = "destroy"

    devices = ET.SubElement(domain, "devices")

    disk = ET.SubElement(
        devices,
        "disk",
        {"type": "file", "device": "disk"},
    )

    ET.SubElement(
        disk,
        "driver",
        {"name": "qemu", "type": "qcow2"},
    )

    # Preview only: the path does not exist in mock mode.
    ET.SubElement(
        disk,
        "source",
        {
            "file": f"/var/lib/chmod777/instances/{vm_id}/disk.qcow2"
        },
    )

    ET.SubElement(
        disk,
        "target",
        {"dev": "vda", "bus": "virtio"},
    )

    ET.SubElement(disk, "serial").text = vm_id

    interface = ET.SubElement(
        devices, "interface", {"type": "network"}
    )

    ET.SubElement(interface, "mac", {"address": vm["mac"]})

    ET.SubElement(
        interface,
        "source",
        {"network": vm["network_ref"]},
    )

    ET.SubElement(interface, "model", {"type": "virtio"})

    if vm["vnc"]:
        graphics = ET.SubElement(
            devices,
            "graphics",
            {
                "type": "vnc",
                "autoport": "yes",
                "listen": "127.0.0.1",
            },
        )

        ET.SubElement(
            graphics,
            "listen",
            {"type": "address", "address": "127.0.0.1"},
        )

        video = ET.SubElement(devices, "video")

        ET.SubElement(video, "model", {"type": "vga"})

    if vm["tpm"]:
        tpm = ET.SubElement(
            devices, "tpm", {"model": "tpm-crb"}
        )

        ET.SubElement(
            tpm,
            "backend",
            {"type": "emulator", "version": "2.0"},
        )

    return ET.tostring(domain, encoding="unicode")
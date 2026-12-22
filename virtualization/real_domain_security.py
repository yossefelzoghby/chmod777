import re
import xml.etree.ElementTree as ET
from pathlib import Path

from .validators import VMError, validate_uuid


def _deny(message):
    raise VMError("DOMAIN_POLICY_VIOLATION", message)


def resolve_network(catalog, network_id, owner_id):
    """Reject ambiguous catalog ownership before any Libvirt operation."""

    network_id = validate_uuid(network_id)
    owner_id = validate_uuid(owner_id)

    network = catalog.get(network_id)

    if (
        not isinstance(network, dict)
        or network.get("owner_id") != owner_id
        or network.get("approved") is not True
    ):
        raise VMError(
            "NETWORK_FORBIDDEN",
            "Network is not approved for this owner.",
        )

    name = network.get("libvirt_name")

    if (
        not isinstance(name, str)
        or not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", name)
    ):
        raise VMError(
            "NETWORK_FORBIDDEN",
            "Invalid approved network reference.",
        )

    for key, other in catalog.items():
        if (
            key != network_id
            and isinstance(other, dict)
            and other.get("approved") is True
            and other.get("libvirt_name") == name
            and other.get("owner_id") != owner_id
        ):
            raise VMError(
                "NETWORK_CONFLICT",
                "Network ownership is ambiguous.",
            )

    return name


def parse_domain(xml, vm_id):
    vm_id = validate_uuid(vm_id)

    try:
        root = ET.fromstring(xml)

    except (ET.ParseError, TypeError):
        _deny("Invalid domain XML.")

    if (
        root.tag != "domain"
        or root.get("type") != "kvm"
        or root.findtext("uuid") != vm_id
        or root.findtext("name") != f"vm-{vm_id}"
    ):
        _deny("Invalid domain identity.")

    if any("}" in node.tag for node in root.iter()):
        _deny("Custom XML namespaces are forbidden.")

    devices = root.find("devices")

    if devices is None:
        _deny("Devices are missing.")

    allowed = {
        "emulator",
        "disk",
        "interface",
        "controller",
        "graphics",
        "video",
        "tpm",
        "memballoon",
        "rng",
        "input",
        "serial",
        "console",
        "audio",
        "watchdog",
    }

    for node in devices:
        if node.tag not in allowed:
            _deny("Unapproved guest device.")

    for label in root.findall(".//seclabel"):
        if (
            label.get("type") == "none"
            or label.get("relabel") == "no"
        ):
            _deny("Security confinement cannot be disabled.")

    if not any(
        label.get("model") == "apparmor"
        and label.get("type") == "dynamic"
        for label in root.findall("seclabel")
    ):
        _deny("Dynamic AppArmor confinement is required.")

    if any(
        root.find(tag) is not None
        for tag in (
            "launchSecurity",
            "memoryBacking",
            "sysinfo",
        )
    ):
        _deny("Unapproved host resource configuration.")

    for emulator in devices.findall("emulator"):
        if emulator.text not in {
            "/usr/bin/qemu-system-x86_64",
            "/usr/bin/kvm",
            "/usr/libexec/qemu-kvm",
        }:
            _deny("Unknown hypervisor executable.")

    for audio in devices.findall("audio"):
        if audio.get("type") != "none":
            _deny("Host audio backend is forbidden.")

    for rng in devices.findall("rng"):
        backend = rng.find("backend")

        if (
            backend is None
            or backend.get("model") != "random"
            or backend.text != "/dev/urandom"
        ):
            _deny("Unapproved random source.")

    for node in (
        devices.findall("serial")
        + devices.findall("console")
    ):
        if node.get("type") != "pty":
            _deny("Unapproved console backend.")

    for graphics in devices.findall("graphics"):
        if (
            graphics.get("type") != "vnc"
            or graphics.get("listen") != "127.0.0.1"
            or graphics.get("socket")
            or graphics.get("websocket") not in {None, "0"}
        ):
            _deny("Console must use local VNC.")

        if any(
            listener.get("type") != "address"
            or listener.get("address") != "127.0.0.1"
            for listener in graphics.findall("listen")
        ):
            _deny("Public console is forbidden.")

    return root


def check_attachment(
    root,
    vm_id,
    disk_path,
    network_ref,
    mac,
    vnc,
):
    devices = root.find("devices")

    disks = devices.findall("disk")
    interfaces = devices.findall("interface")

    if len(disks) != 1 or len(interfaces) != 1:
        _deny("Only one approved disk and network are supported.")

    disk = disks[0]
    interface = interfaces[0]

    source = disk.find("source")
    driver = disk.find("driver")
    target = disk.find("target")

    expected = Path(disk_path)

    if (
        not expected.is_absolute()
        or expected.resolve() != expected
        or not expected.is_file()
        or expected.name != "disk.qcow2"
        or expected.parent.name != vm_id
    ):
        _deny("Invalid protected disk path.")

    if (
        disk.get("type") != "file"
        or disk.get("device") != "disk"
        or source is None
        or source.get("file") != str(expected)
        or source.get("dev")
        or source.get("name")
        or driver is None
        or driver.get("type") != "qcow2"
        or target is None
        or target.get("bus") not in {"virtio", "sata"}
        or disk.findtext("serial") != vm_id
    ):
        _deny("Unexpected disk attachment.")

    if any(
        disk.find(tag) is not None
        for tag in (
            "readonly",
            "shareable",
            "mirror",
            "auth",
            "encryption",
            "reservations",
            "dataStore",
        )
    ):
        _deny("Unapproved disk option.")

    if (
        source is not None
        and any(child.tag != "seclabel" for child in source)
    ):
        _deny("Unapproved disk source.")

    if any(
        interface.find(tag) is not None
        for tag in (
            "script",
            "downscript",
            "virtualport",
            "hostdev",
            "backend",
        )
    ):
        _deny("Unapproved network backend.")

    network = interface.find("source")
    mac_node = interface.find("mac")

    if (
        interface.get("type") != "network"
        or network is None
        or network.get("network") != network_ref
        or any(
            key not in {"network", "bridge", "portid"}
            for key in network.attrib
        )
        or not re.fullmatch(
            r"[A-Za-z0-9_.-]{1,100}",
            network_ref,
        )
        or mac_node is None
        or mac_node.get("address") != mac
    ):
        _deny("Unexpected network attachment.")

    if len(devices.findall("graphics")) != int(bool(vnc)):
        _deny("Unexpected console configuration.")


def _check_profile_devices(root, profile):
    disk = root.find("./devices/disk")
    interface = root.find("./devices/interface")

    if disk is None or interface is None:
        _deny("Expected devices unavailable.")

    target = disk.find("target")
    model = interface.find("model")

    bus = profile.get("disk_bus", "virtio")
    nic = profile.get("network_model", "virtio")

    if (
        bus not in {"virtio", "sata"}
        or target is None
        or target.get("bus") != bus
        or target.get("dev") != (
            "vda" if bus == "virtio" else "sda"
        )
    ):
        _deny("Unexpected disk controller.")

    if (
        nic not in {"virtio", "e1000", "e1000e"}
        or model is None
        or model.get("type") != nic
    ):
        _deny("Unexpected network adapter.")

    # Libvirt may include a discovered backing chain in live XML.
    # Only the approved master image is valid.

    backing = disk.find("backingStore")

    if backing is None:
        return

    source = disk.find("source")
    filename = profile.get("filename")

    if (
        not isinstance(filename, str)
        or Path(filename).name != filename
        or not filename.endswith(".qcow2")
        or source is None
    ):
        _deny("Unverified XML backing reference.")

    path = Path(source.get("file", ""))

    if (
        len(path.parents) < 4
        or path.parents[2].name != "instances"
    ):
        _deny("Unverified XML backing reference.")

    expected = path.parents[3] / "templates" / filename

    ref = backing.find("source")
    fmt = backing.find("format")

    if (
        backing.get("type") != "file"
        or ref is None
        or ref.get("file") != str(expected)
        or not expected.is_file()
        or expected.resolve() != expected
        or fmt is None
        or fmt.get("type") != "qcow2"
        or any(child.tag != "seclabel" for child in ref)
        or any(
            child.tag not in {
                "source",
                "format",
                "backingStore",
            }
            for child in backing
        )
    ):
        _deny("Unexpected XML backing chain.")

    end = backing.find("backingStore")

    if end is not None and (len(end) or end.attrib):
        _deny("Additional backing layers are forbidden.")


def check_firmware(root, profile):
    _check_profile_devices(root, profile)

    os_node = root.find("os")

    firmware = profile.get("firmware", "bios")

    if os_node is None or firmware not in {"bios", "uefi"}:
        _deny("Invalid firmware.")

    efi = (
        os_node.get("firmware") == "efi"
        or os_node.find("nvram") is not None
        or (
            os_node.find("loader") is not None
            and os_node.find("loader").get("type") == "pflash"
        )
    )

    if efi != (firmware == "uefi"):
        _deny("Unexpected boot firmware.")

    nvram = os_node.find("nvram")

    if nvram is not None:

        if nvram.get("type", "file") != "file":
            _deny("Only managed file NVRAM is supported.")

        source = nvram.find("source")

        filename = (
            source.get("file")
            if source is not None
            else nvram.text
        )

        if not filename:
            _deny("Unknown NVRAM storage.")

        path = Path(filename)
        name = root.findtext("name")

        if (
            path.parent != Path("/var/lib/libvirt/qemu/nvram")
            or path.name not in {
                name + "_VARS.fd",
                name + "_VARS.qcow2",
            }
            or path.resolve() != path
        ):
            _deny("NVRAM is not in the expected managed location.")

    loader = os_node.find("loader")

    if loader is not None:

        path = Path(loader.text or "")

        if (
            loader.get("readonly") != "yes"
            or not path.is_absolute()
            or not any(
                path.is_relative_to(Path(base))
                for base in (
                    "/usr/share/OVMF",
                    "/usr/share/edk2",
                    "/usr/share/qemu",
                )
            )
        ):
            _deny("Unapproved firmware loader.")

    if profile.get("secure_boot"):

        features = {
            node.get("name"): node.get("enabled")
            for node in os_node.findall("./firmware/feature")
        }

        if (
            features.get("secure-boot") != "yes"
            or features.get("enrolled-keys") != "yes"
        ):
            _deny("Secure Boot configuration mismatch.")

    tpms = root.findall("./devices/tpm")

    if len(tpms) != int(bool(profile.get("tpm"))):
        _deny("Unexpected TPM configuration.")

    if tpms:

        backend = tpms[0].find("backend")

        if (
            backend is None
            or backend.get("type") != "emulator"
            or backend.get("version") != "2.0"
            or backend.find("source") is not None
        ):
            _deny("Only independent emulated TPM 2.0 is supported.")
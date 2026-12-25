import time
import math
import threading
import xml.etree.ElementTree as ET

from pathlib import Path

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


class RealLibvirtConnection:

    mode = "real"

    def __init__(self):
        try:
            import libvirt

        except ImportError:
            raise VMError(
                "LIBVIRT_UNAVAILABLE",
                "Python Libvirt bindings are not installed.",
            ) from None

        self.libvirt = libvirt
        self.uri = "qemu:///system"
        self.connection = None
        self.lock = threading.RLock()

    def _drop_connection(self):

        connection = self.connection

        self.connection = None

        if connection is not None:

            try:
                connection.close()

            except self.libvirt.libvirtError:
                pass

    def _connect(self):

        with self.lock:

            if self.connection is not None:

                try:
                    if self.connection.isAlive() == 1:
                        return self.connection

                except self.libvirt.libvirtError:
                    pass

                self._drop_connection()

            try:

                self.connection = self.libvirt.open(self.uri)

                if (
                    self.connection is None
                    or self.connection.isAlive() != 1
                ):

                    self._drop_connection()

                    raise VMError(
                        "LIBVIRT_UNAVAILABLE",
                        "Could not connect to Libvirt.",
                    )

                return self.connection

            except self.libvirt.libvirtError:

                self._drop_connection()

                raise VMError(
                    "LIBVIRT_UNAVAILABLE",
                    "Libvirt connection failed.",
                ) from None

    def connect(self):

        self._connect()

        return {
            "connected": True,
            "mode": "real",
            "real_hypervisor": True,
        }

    def close(self):

        with self.lock:
            self._drop_connection()

    def get_domain(self, vm_id):

        vm_id = validate_uuid(vm_id)

        try:

            domain = self._connect().lookupByUUIDString(vm_id)

            if domain.name() != f"vm-{vm_id}":

                raise VMError(
                    "DOMAIN_FORBIDDEN",
                    "Domain is not managed by this engine.",
                )

            return domain

        except self.libvirt.libvirtError as exc:

            if (
                exc.get_error_code()
                == self.libvirt.VIR_ERR_NO_DOMAIN
            ):

                raise VMError(
                    "NOT_FOUND",
                    "Virtual machine was not found.",
                ) from None

            raise VMError(
                "LIBVIRT_ERROR",
                "Could not retrieve virtual machine.",
            ) from None

    def list_domains(self):

        try:
            return self._connect().listAllDomains(0)

        except self.libvirt.libvirtError:

            raise VMError(
                "LIBVIRT_ERROR",
                "Could not retrieve domain inventory.",
            ) from None

    def _state(self, domain):

        state, _ = domain.state()

        states = {
            self.libvirt.VIR_DOMAIN_RUNNING: "running",
            self.libvirt.VIR_DOMAIN_BLOCKED: "running",
            self.libvirt.VIR_DOMAIN_PAUSED: "paused",
            self.libvirt.VIR_DOMAIN_SHUTDOWN: "stopping",
            self.libvirt.VIR_DOMAIN_SHUTOFF: "stopped",
            self.libvirt.VIR_DOMAIN_CRASHED: "failed",
        }

        return states.get(state, "unknown")

    def get_state(self, vm_id):

        try:

            return self._state(
                self.get_domain(vm_id)
            )

        except self.libvirt.libvirtError:

            raise VMError(
                "LIBVIRT_ERROR",
                "Could not retrieve VM state.",
            ) from None

    def _wait_for_state(
        self,
        vm_id,
        expected_state,
        timeout=60,
    ):

        if (
            type(timeout) not in (int, float)
            or not math.isfinite(timeout)
            or timeout <= 0
        ):

            raise VMError(
                "INVALID_TIMEOUT",
                "Invalid state observation timeout.",
            )

        deadline = time.monotonic() + timeout

        unavailable = False

        while time.monotonic() < deadline:

            try:

                state = self.get_state(vm_id)

            except VMError as exc:

                if exc.code not in {
                    "LIBVIRT_UNAVAILABLE",
                    "LIBVIRT_ERROR",
                }:
                    raise

                # Retry state observation only.
                # Never repeat an unconfirmed mutating operation.

                unavailable = True

            else:

                unavailable = False

                if state == expected_state:
                    return state

                if state == "failed":

                    raise VMError(
                        "VM_FAILED",
                        "Virtual machine entered a failed state.",
                    )

            remaining = deadline - time.monotonic()

            if remaining > 0:

                time.sleep(
                    min(0.5, remaining)
                )

        if unavailable:

            raise VMError(
                "STATE_OBSERVATION_UNAVAILABLE",
                "VM state could not be confirmed after connection loss.",
            )

        raise VMError(
            "STATE_TIMEOUT",
            "Expected VM state was not confirmed.",
        )

    def create(self, vm_id, domain_xml):

        vm_id = validate_uuid(vm_id)

        parse_domain(
            domain_xml,
            vm_id,
        )

        try:

            connection = self._connect()

            try:
                connection.lookupByUUIDString(vm_id)

            except self.libvirt.libvirtError as exc:

                if (
                    exc.get_error_code()
                    != self.libvirt.VIR_ERR_NO_DOMAIN
                ):
                    raise

            else:

                raise VMError(
                    "ALREADY_EXISTS",
                    "VM identifier already exists.",
                )

            try:

                connection.lookupByName(
                    f"vm-{vm_id}"
                )

            except self.libvirt.libvirtError as exc:

                if (
                    exc.get_error_code()
                    != self.libvirt.VIR_ERR_NO_DOMAIN
                ):
                    raise

            else:

                raise VMError(
                    "ALREADY_EXISTS",
                    "VM domain name already exists.",
                )

            connection.defineXMLFlags(
                domain_xml,
                self.libvirt.VIR_DOMAIN_DEFINE_VALIDATE,
            )

            return self._wait_for_state(
                vm_id,
                "stopped",
                timeout=15,
            )

        except self.libvirt.libvirtError:

            raise VMError(
                "DOMAIN_CREATION_FAILED",
                "Could not define virtual machine.",
            ) from None

    def _require_state(self, domain, allowed):

        if self._state(domain) not in allowed:

            raise VMError(
                "INVALID_STATE",
                "Operation is not allowed in current state.",
            )

    def transition(
        self,
        vm_id,
        action,
        *,
        retain_firmware=True,
    ):

        allowed_actions = {
            "start": {"stopped"},
            "shutdown": {"running"},
            "force_stop": {
                "running",
                "paused",
                "stopping",
            },
            "restart": {"running"},
            "pause": {"running"},
            "resume": {"paused"},
            "delete": {"stopped"},
        }

        if action not in allowed_actions:

            raise VMError(
                "INVALID_ACTION",
                "Unsupported VM operation.",
            )

        with self.lock:

            domain = self.get_domain(vm_id)

            try:

                self._require_state(
                    domain,
                    allowed_actions[action],
                )

                if action == "start":

                    domain.create()

                    return self._wait_for_state(
                        vm_id,
                        "running",
                    )

                if action == "shutdown":

                    domain.shutdown()

                    return self._wait_for_state(
                        vm_id,
                        "stopped",
                        timeout=120,
                    )

                if action == "force_stop":

                    domain.destroy()

                    return self._wait_for_state(
                        vm_id,
                        "stopped",
                    )

                if action == "restart":

                    domain.shutdown()

                    self._wait_for_state(
                        vm_id,
                        "stopped",
                        timeout=120,
                    )

                    domain = self.get_domain(vm_id)

                    domain.create()

                    return self._wait_for_state(
                        vm_id,
                        "running",
                    )

                if action == "pause":

                    domain.suspend()

                    return self._wait_for_state(
                        vm_id,
                        "paused",
                    )

                if action == "resume":

                    domain.resume()

                    return self._wait_for_state(
                        vm_id,
                        "running",
                    )

                if action == "delete":

                    if domain.isActive():

                        raise VMError(
                            "INVALID_STATE",
                            "Domain must be inactive.",
                        )

                    if type(retain_firmware) is not bool:

                        raise VMError(
                            "INVALID_CONFIG",
                            "Invalid firmware retention policy.",
                        )

                    xml = parse_domain(
                        domain.XMLDesc(
                            self.libvirt.VIR_DOMAIN_XML_INACTIVE
                        ),
                        vm_id,
                    )

                    flags = 0

                    has_nvram = (
                        xml.find("./os/nvram") is not None
                        or xml.find("./os").get("firmware") == "efi"
                    )

                    has_tpm = (
                        xml.find("./devices/tpm") is not None
                    )

                    for enabled, keep, remove in (
                        (
                            has_nvram,
                            "VIR_DOMAIN_UNDEFINE_KEEP_NVRAM",
                            "VIR_DOMAIN_UNDEFINE_NVRAM",
                        ),
                        (
                            has_tpm,
                            "VIR_DOMAIN_UNDEFINE_KEEP_TPM",
                            "VIR_DOMAIN_UNDEFINE_TPM",
                        ),
                    ):

                        if enabled:

                            flag = getattr(
                                self.libvirt,
                                keep if retain_firmware else remove,
                                None,
                            )

                            if flag is None:

                                raise VMError(
                                    "FIRMWARE_POLICY_UNSUPPORTED",
                                    "Required firmware operation is unavailable.",
                                )

                            flags |= flag

                    if flags:

                        domain.undefineFlags(flags)

                    else:

                        domain.undefine()

                    try:

                        self.get_domain(vm_id)

                    except VMError as exc:

                        if exc.code == "NOT_FOUND":
                            return "deleted"

                        raise

                    raise VMError(
                        "DELETE_UNCONFIRMED",
                        "Domain removal was not confirmed.",
                    )

            except self.libvirt.libvirtError:

                raise VMError(
                    "HYPERVISOR_OPERATION_FAILED",
                    "Virtual machine operation failed.",
                ) from None

    def verify_configuration(
        self,
        vm_id,
        disk_path,
        network_ref,
        mac,
        vnc,
        profile,
    ):

        domain = self.get_domain(vm_id)

        try:

            root = parse_domain(
                domain.XMLDesc(
                    self.libvirt.VIR_DOMAIN_XML_INACTIVE
                ),
                vm_id,
            )

            check_attachment(
                root,
                vm_id,
                disk_path,
                network_ref,
                mac,
                vnc,
            )

            check_firmware(
                root,
                profile,
            )

            if domain.isActive():

                live = parse_domain(
                    domain.XMLDesc(0),
                    vm_id,
                )

                check_attachment(
                    live,
                    vm_id,
                    disk_path,
                    network_ref,
                    mac,
                    vnc,
                )

                check_firmware(
                    live,
                    profile,
                )

        except self.libvirt.libvirtError:

            raise VMError(
                "CONFIGURATION_UNAVAILABLE",
                "Could not verify domain configuration.",
            ) from None

    def get_configuration(self, vm_id):

        domain = self.get_domain(vm_id)

        try:

            info = domain.info()

            return {
                "vm_id": domain.UUIDString(),
                "state": self._state(domain),
                "vcpu": info[3],
                "ram_mib": info[1] // 1024,
                "simulated": False,
            }

        except self.libvirt.libvirtError:

            raise VMError(
                "LIBVIRT_ERROR",
                "Could not retrieve configuration.",
            ) from None

    def update_hardware(
        self,
        vm_id,
        vcpu,
        ram_mib,
    ):

        validate_integer(
            vcpu,
            1,
            64,
            "vCPU",
        )

        validate_integer(
            ram_mib,
            512,
            262144,
            "RAM",
        )

        with self.lock:

            domain = self.get_domain(vm_id)

            try:

                self._require_state(
                    domain,
                    {"stopped"},
                )

                xml = parse_domain(
                    domain.XMLDesc(
                        self.libvirt.VIR_DOMAIN_XML_INACTIVE
                    ),
                    vm_id,
                )

                cpu_node = xml.find("vcpu")

                cpu_node.text = str(vcpu)

                if "current" in cpu_node.attrib:

                    cpu_node.set(
                        "current",
                        str(vcpu),
                    )

                for tag in ("memory", "currentMemory"):

                    node = xml.find(tag)

                    if node is None:

                        node = ET.SubElement(
                            xml,
                            tag,
                        )

                    node.set("unit", "MiB")

                    node.text = str(ram_mib)

                self._connect().defineXMLFlags(
                    ET.tostring(
                        xml,
                        encoding="unicode",
                    ),
                    self.libvirt.VIR_DOMAIN_DEFINE_VALIDATE,
                )

                actual = self.get_configuration(vm_id)

                if (
                    actual["vcpu"] != vcpu
                    or actual["ram_mib"] != ram_mib
                ):

                    raise VMError(
                        "HARDWARE_UPDATE_UNCONFIRMED",
                        "Hardware allocation does not match.",
                    )

                return actual

            except self.libvirt.libvirtError:

                raise VMError(
                    "HARDWARE_UPDATE_FAILED",
                    "Could not update VM hardware.",
                ) from None

    def assert_disk_unused(
        self,
        disk_path,
        allow_inactive_vm=None,
    ):

        expected = Path(disk_path).resolve()

        try:

            for domain in self.list_domains():

                if (
                    allow_inactive_vm is not None
                    and domain.UUIDString() == allow_inactive_vm
                    and not domain.isActive()
                ):
                    continue

                configurations = [
                    domain.XMLDesc(0)
                ]

                if domain.isPersistent():

                    configurations.append(
                        domain.XMLDesc(
                            self.libvirt.VIR_DOMAIN_XML_INACTIVE
                        )
                    )

                for xml in configurations:

                    root = ET.fromstring(xml)

                    for source in root.findall(
                        "./devices/disk//source"
                    ):

                        filename = source.get("file")

                        if (
                            filename
                            and Path(filename).resolve() == expected
                        ):

                            raise VMError(
                                "DISK_IN_USE",
                                "Disk is attached to a domain.",
                            )

        except (
            self.libvirt.libvirtError,
            ET.ParseError,
            OSError,
        ):

            raise VMError(
                "DISK_USAGE_UNKNOWN",
                "Could not verify disk attachment.",
            ) from None
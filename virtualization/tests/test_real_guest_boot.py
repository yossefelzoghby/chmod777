import ipaddress
import json
import os
import re
import shlex
import socket
import subprocess
import time
import unittest
import xml.etree.ElementTree as ET

from pathlib import Path
from uuid import uuid4

from virtualization.validators import TrustedContext, VMError
from virtualization.lifecycle_listener import LifecycleListener
from virtualization.recovery_manager import RecoveryManager


@unittest.skipUnless(
    os.getenv("RUN_REAL_VM_TESTS") == "1",
    "Requires explicitly authorized Ubuntu KVM lab",
)
class TestRealGuestBoot(unittest.TestCase):

    def setUp(self):
        from virtualization.real_vm_manager import RealVMManager

        self.settings = json.loads(
            Path(
                os.environ["VIRTUALIZATION_LAB_SETTINGS"]
            ).read_text()
        )

        self.ssh = self.settings["lab_ssh"]

        self.assertRegex(
            self.ssh["user"],
            r"^[a-z_][a-z0-9_-]{0,31}$",
        )

        self.assertEqual(
            self.ssh["host_alias"],
            "chmod777-lab-guest",
        )

        for key in ("identity_file", "known_hosts"):
            path = Path(self.ssh[key])

            self.assertTrue(
                path.is_absolute()
                and path.is_file()
            )

        self.a, self.b = [
            TrustedContext(
                actor_id=self.settings[key],
                active=True,
                permissions=frozenset({
                    "vm.force_stop",
                    "host.metrics",
                }),
            )
            for key in (
                "lab_owner_id",
                "lab_owner_b_id",
            )
        ]

        self.assertNotEqual(
            self.a.actor_id,
            self.b.actor_id,
        )

        identities = {
            ctx.actor_id: ctx
            for ctx in (self.a, self.b)
        }

        def provider(context):
            if context.actor_id not in identities:
                raise VMError(
                    "FORBIDDEN",
                    "Unknown lab identity.",
                )

            return identities[context.actor_id]

        self.factory = lambda: RealVMManager(
            db_path=self.settings["db_path"],
            storage_root=self.settings["storage_root"],
            approved_templates=self.settings[
                "approved_templates"
            ],
            approved_networks=self.settings[
                "approved_networks"
            ],
            context_provider=provider,
        )

        self.m = self.factory()

        self.addCleanup(
            lambda: self.m.hypervisor.close()
        )

    def _cleanup(self, vm_id, context):
        RecoveryManager(self.m).reconcile()

        vm = self.m.get_vm_details(
            vm_id,
            context,
        )

        self.assertFalse(
            vm["recovery_required"],
            f"Manual recovery needed: {vm_id}",
        )

        if vm["state"] in {
            "running",
            "paused",
            "stopping",
        }:
            self.m.force_stop_vm(
                vm_id,
                context,
            )

        self.m.delete_vm(
            vm_id,
            context,
            retain_disk=False,
        )

    def _create(self, key, context):
        config = dict(
            self.settings[key],
            vm_id=str(uuid4()),
            start=False,
        )

        print(
            "Dedicated test VM:",
            config["vm_id"],
            flush=True,
        )

        start = time.monotonic()

        vm = self.m.create_vm(
            config,
            context,
        )

        self.addCleanup(
            self._cleanup,
            vm["vm_id"],
            context,
        )

        print(
            "Provisioning seconds:",
            round(time.monotonic() - start, 3),
            flush=True,
        )

        return vm["vm_id"]

    def _addresses(self, vm_id, context):
        vm = self.m._get_vm(
            vm_id,
            context,
        )

        network = (
            self.m.hypervisor
            ._connect()
            .networkLookupByName(vm["network_ref"])
        )

        root = ET.fromstring(
            network.XMLDesc(0)
        )

        self.assertIsNone(
            root.find("forward"),
            "Lab network must be isolated",
        )

        ip = root.find("ip")

        subnet = ipaddress.ip_network(
            f"{ip.get('address')}/{ip.get('netmask')}",
            strict=False,
        )

        for lease in network.DHCPLeases(vm["mac"]):

            if (
                lease["type"]
                != self.m.hypervisor.libvirt.VIR_IP_ADDR_TYPE_IPV4
            ):
                continue

            address = ipaddress.IPv4Address(
                lease["ipaddr"]
            )

            if (
                lease["expirytime"] > time.time()
                and address in subnet
            ):
                yield str(address)

    def _ssh(self, address, command, timeout=10):
        args = [
            "/usr/bin/ssh",
            "-F",
            "/dev/null",
            "-o",
            "BatchMode=yes",
            "-o",
            "StrictHostKeyChecking=yes",
            "-o",
            "IdentitiesOnly=yes",
            "-o",
            "GlobalKnownHostsFile=/dev/null",
            "-o",
            "ConnectTimeout=3",
            "-o",
            "UserKnownHostsFile="
            + self.ssh["known_hosts"],
            "-o",
            "HostKeyAlias="
            + self.ssh["host_alias"],
            "-i",
            self.ssh["identity_file"],
            self.ssh["user"] + "@" + address,
            command,
        ]

        return subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )

    def _wait_boot(self, vm_id, context, started):
        deadline = time.monotonic() + 300

        while time.monotonic() < deadline:

            for address in self._addresses(
                vm_id,
                context,
            ):
                try:
                    result = self._ssh(
                        address,
                        "cat /proc/sys/kernel/random/boot_id",
                    )

                    value = result.stdout.strip()

                    if (
                        result.returncode == 0
                        and re.fullmatch(
                            r"[0-9a-f-]{36}",
                            value,
                        )
                    ):
                        self.assertEqual(
                            self._guest(
                                address,
                                "uname -s",
                            ),
                            "Linux",
                        )

                        print(
                            "Guest boot verified:",
                            vm_id,
                            "seconds:",
                            round(
                                time.monotonic() - started,
                                3,
                            ),
                            flush=True,
                        )

                        return address, value

                except subprocess.TimeoutExpired:
                    pass

            time.sleep(2)

        self.fail(
            "SSH-authenticated Linux boot not confirmed: "
            + vm_id
        )

    def _guest(self, address, command):
        result = self._ssh(
            address,
            command,
        )

        self.assertEqual(
            result.returncode,
            0,
            "Guest command failed",
        )

        return result.stdout.strip()

    def _console_and_confinement(
        self,
        vm_id,
        context,
    ):
        self.m._verify_domain(
            self.m._get_vm(
                vm_id,
                context,
            )
        )

        domain = self.m.hypervisor.get_domain(vm_id)

        label, enforcing = domain.securityLabel()

        self.assertTrue(
            label and enforcing,
            "Guest confinement is not enforcing",
        )

        xml = ET.fromstring(
            domain.XMLDesc(0)
        )

        graphics = xml.find("./devices/graphics")

        self.assertEqual(
            graphics.get("listen"),
            "127.0.0.1",
        )

        port = int(graphics.get("port"))

        self.assertTrue(
            5900 <= port <= 65535
        )

        with socket.create_connection(
            ("127.0.0.1", port),
            timeout=3,
        ) as connection:

            with connection.makefile("rb") as stream:

                self.assertTrue(
                    stream.read(12).startswith(b"RFB ")
                )

        print(
            "Enforced confinement and local VNC protocol verified:",
            vm_id,
            flush=True,
        )

    def _deny_guest_traffic(
        self,
        source,
        target,
    ):
        script = (
            "import socket, sys\n"
            "try:\n"
            " socket.create_connection((sys.argv[1], 22), 3).close()\n"
            "except OSError:\n"
            ' print("blocked")\n'
            "else:\n"
            ' print("reachable")\n'
        )

        command = (
            "python3 -c "
            + shlex.quote(script)
            + " "
            + shlex.quote(target)
        )

        self.assertEqual(
            self._guest(source, command),
            "blocked",
        )

    def test_linux_boot_persistence_and_recovery(self):

        listener = LifecycleListener(self.m)

        listener.start()

        self.addCleanup(listener.stop)

        self.assertTrue(
            listener.connected.wait(15),
            "Lifecycle subscription unavailable",
        )

        id_a = self._create(
            "demo_vm",
            self.a,
        )

        id_b = self._create(
            "demo_vm_b",
            self.b,
        )

        started_a = time.monotonic()

        self.m.start_vm(
            id_a,
            self.a,
        )

        started_b = time.monotonic()

        self.m.start_vm(
            id_b,
            self.b,
        )

        addr_a, boot_a = self._wait_boot(
            id_a,
            self.a,
            started_a,
        )

        addr_b, _ = self._wait_boot(
            id_b,
            self.b,
            started_b,
        )

        self.assertNotEqual(
            addr_a,
            addr_b,
        )

        self._console_and_confinement(
            id_a,
            self.a,
        )

        self._console_and_confinement(
            id_b,
            self.b,
        )

        self._deny_guest_traffic(
            addr_a,
            addr_b,
        )

        self._deny_guest_traffic(
            addr_b,
            addr_a,
        )

        with self.assertRaises(VMError) as denied:

            self.m.force_stop_vm(
                id_a,
                self.b,
            )

        self.assertEqual(
            denied.exception.code,
            "FORBIDDEN",
        )

        marker = ".chmod777-" + id_a

        self._guest(
            addr_a,
            "umask 077; printf %s "
            + shlex.quote(id_a)
            + " > "
            + shlex.quote(marker)
            + "; sync",
        )

        self.m.pause_vm(
            id_a,
            self.a,
        )

        self.assertEqual(
            self.m.get_vm_status(
                id_a,
                self.a,
            )["state"],
            "paused",
        )

        self.m.resume_vm(
            id_a,
            self.a,
        )

        self.m.get_vm_metrics(
            id_a,
            self.a,
        )

        time.sleep(1)

        metrics = self.m.get_vm_metrics(
            id_a,
            self.a,
        )

        self.assertIsNotNone(
            metrics["cpu_usage_percent"]
        )

        self.assertIsNotNone(
            metrics["disk_read_bytes"]
        )

        self.assertIsNotNone(
            metrics["network_rx_bytes"]
        )

        print(
            "Real metrics:",
            json.dumps(metrics),
            flush=True,
        )

        self.m.shutdown_vm(
            id_a,
            self.a,
        )

        current = self.m.get_vm_details(
            id_a,
            self.a,
        )

        updated = self.m.update_vm_resources(
            id_a,
            {
                "disk_gib": current["disk_gib"] + 1,
            },
            self.a,
        )

        disk = self.m.disks.inspect_disk(
            updated["disk"],
            self.a.actor_id,
        )

        self.assertEqual(
            disk["virtual_size_gib"],
            current["disk_gib"] + 1,
        )

        started = time.monotonic()

        self.m.start_vm(
            id_a,
            self.a,
        )

        addr_a, boot_after = self._wait_boot(
            id_a,
            self.a,
            started,
        )

        self.assertNotEqual(
            boot_a,
            boot_after,
        )

        self.assertEqual(
            self._guest(
                addr_a,
                "cat " + shlex.quote(marker),
            ),
            id_a,
        )

        started = time.monotonic()

        self.m.restart_vm(
            id_a,
            self.a,
        )

        addr_a, restarted = self._wait_boot(
            id_a,
            self.a,
            started,
        )

        self.assertNotEqual(
            boot_after,
            restarted,
        )

        self.assertEqual(
            self._guest(
                addr_a,
                "cat " + shlex.quote(marker),
            ),
            id_a,
        )

        # Simulate a missed event on this disposable guest only.
        listener.stop()

        recovery = RecoveryManager(self.m)

        recovery.reconcile()

        with self.m.store.transaction() as conn:
            events = [
                json.loads(row["payload"])
                for row in conn.execute(
                    """
                    SELECT payload FROM vm_events
                    WHERE vm_id = ?
                    """,
                    (id_a,),
                )
            ]

        self.assertTrue(
            any(
                e["resource_id"] == id_a
                and e["event_type"] in {
                    "lifecycle_observed",
                    "state_observed",
                }
                for e in events
            )
        )

        self.m.hypervisor.transition(
            id_b,
            "force_stop",
        )

        self.m.hypervisor.close()

        self.m = self.factory()

        report = RecoveryManager(
            self.m
        ).reconcile()

        self.assertIn(
            id_b,
            report["reconciled"],
        )

        self.assertEqual(
            self.m.get_vm_status(
                id_b,
                self.b,
            )["state"],
            "stopped",
        )

        self.assertFalse(
            self.m.get_vm_details(
                id_b,
                self.b,
            )["reconciliation_required"]
        )

        print(
            "Missed-event and worker restart recovery verified",
            flush=True,
        )
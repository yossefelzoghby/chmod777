import os
import json
import math

from uuid import uuid4
from datetime import datetime

from .validators import VMError, validate_uuid
from .event_store import utc_now


class RecoveryManager:

    def __init__(self, manager):
        self.manager = manager

        with manager.store.transaction() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS lifecycle_observations (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    observation_id TEXT UNIQUE NOT NULL,
                    payload TEXT NOT NULL,
                    processed INTEGER NOT NULL DEFAULT 0
                )
            """)

    def _valid_vm(self, vm):
        try:
            if not isinstance(vm, dict) or vm.get("simulated") is not False:
                return False

            for key in ("vm_id", "owner_id"):
                if validate_uuid(vm[key]) != vm[key]:
                    return False

            if vm["state"] not in {
                "creating", "stopped", "running", "paused",
                "stopping", "failed", "deleting", "deleted",
            }:
                return False

            if any(
                type(vm[key]) is not int or vm[key] <= 0
                for key in ("vcpu", "ram_mib", "disk_gib")
            ):
                return False

            if type(vm["disk"]["allocated"]) is not bool:
                return False

            runtime = vm["runtime"]

            if (
                not isinstance(runtime, dict)
                or not set(self.manager.runtime.initialize()) <= set(runtime)
            ):
                return False

            for key in (
                "last_observed_at",
                "running_since",
                "paused_since",
                "session_since",
            ):
                if runtime[key] is not None:
                    stamp = datetime.fromisoformat(runtime[key])

                    if stamp.tzinfo is None:
                        return False

            for key in (
                "accumulated_running_seconds",
                "accumulated_paused_seconds",
                "uncertain_seconds",
            ):
                if (
                    type(runtime[key]) not in (int, float)
                    or not math.isfinite(runtime[key])
                    or runtime[key] < 0
                ):
                    return False

            if not isinstance(runtime["uncertain_intervals"], list):
                return False

            pending = vm.get("pending_operation")

            if pending is not None and (
                not isinstance(pending, dict)
                or not isinstance(pending.get("action"), str)
            ):
                return False

            return True

        except (
            KeyError,
            ValueError,
            TypeError,
            OverflowError,
            VMError,
        ):
            return False

    def record_observation(self, observation):

        observation = dict(observation)

        observation.setdefault(
            "observation_id",
            str(uuid4()),
        )

        with self.manager.store.transaction() as conn:

            conn.execute("""
                INSERT OR IGNORE INTO lifecycle_observations
                (observation_id, payload)
                VALUES (?, ?)
            """, (
                observation["observation_id"],
                json.dumps(observation),
            ))

        return observation["observation_id"]

    def _apply_observations(self, report):

        m = self.manager

        with m.store.transaction() as conn:

            rows = conn.execute("""
                SELECT sequence, payload
                FROM lifecycle_observations
                WHERE processed = 0
                ORDER BY sequence
                LIMIT 1000
            """).fetchall()

            for row in rows:

                try:
                    o = json.loads(row["payload"])

                    stamp = datetime.fromisoformat(
                        o["observed_at"]
                    )

                    if (
                        stamp.tzinfo is None
                        or validate_uuid(o["vm_id"]) != o["vm_id"]
                    ):
                        raise ValueError

                    if o.get("state") not in (
                        None, "running", "paused",
                        "stopped", "stopping", "failed",
                    ):
                        raise ValueError

                    if stamp > datetime.fromisoformat(utc_now()):
                        raise ValueError

                    vm = m.store.get_vm(conn, o["vm_id"])

                    if vm is not None and not self._valid_vm(vm):
                        raise ValueError

                except (KeyError, ValueError, TypeError, VMError):

                    conn.execute("""
                        UPDATE lifecycle_observations
                        SET processed = -1
                        WHERE sequence = ?
                    """, (row["sequence"],))

                    report["errors"].append(
                        "OBSERVATION_REVIEW_REQUIRED"
                    )

                    continue

                if vm and vm["state"] != "deleted":

                    previous = vm["state"]
                    observed = o.get("state")
                    last = vm["runtime"].get("last_observed_at")

                    timely = (
                        not last
                        or datetime.fromisoformat(o["observed_at"])
                        >= datetime.fromisoformat(last)
                    )

                    changed = (
                        not vm.get("pending_operation")
                        and timely
                        and observed in {
                            "running", "paused", "stopped",
                            "stopping", "failed",
                        }
                        and observed != previous
                    )

                    if changed:

                        m.runtime.observe(
                            vm["runtime"],
                            observed,
                            o["observed_at"],
                            continuity_confirmed=False,
                        )

                        vm.update(
                            state=observed,
                            updated_at=o["observed_at"],
                        )

                        m.store.save_vm(conn, vm)
                        m.monitor.reset_cpu_sample(vm["vm_id"])

                    m.store.append_event(
                        conn,
                        vm,
                        "state_observed" if changed else "lifecycle_observed",
                        previous,
                        vm["state"],
                        occurred_at=o["observed_at"],
                        uncertain=True,
                        reconciliation={
                            **o,
                            "usage": m.runtime.get_runtime(vm["runtime"]),
                        },
                    )

                conn.execute("""
                    UPDATE lifecycle_observations
                    SET processed = 1
                    WHERE sequence = ?
                """, (row["sequence"],))

            more = conn.execute("""
                SELECT 1 FROM lifecycle_observations
                WHERE processed = 0
                LIMIT 1
            """).fetchone()

            quarantined = conn.execute("""
                SELECT COUNT(*)
                FROM lifecycle_observations
                WHERE processed = -1
            """).fetchone()[0]

            if quarantined:
                report["quarantined_observations"] = quarantined

        return bool(rows) or bool(more)

    def _commit(self, vm, state, event, **details):

        m = self.manager
        old = vm["state"]
        now = utc_now()

        m.runtime.observe(
            vm["runtime"],
            state,
            now,
            continuity_confirmed=False,
        )

        vm["state"] = state
        vm["pending_operation"] = None
        vm["updated_at"] = now

        with m.store.transaction() as conn:

            m.store.save_vm(conn, vm)

            m.store.append_event(
                conn,
                vm,
                event,
                old,
                state,
                occurred_at=now,
                uncertain=True,
                reconciliation={
                    **details,
                    "usage": m.runtime.get_runtime(vm["runtime"]),
                },
            )

        m.monitor.reset_cpu_sample(vm["vm_id"])

    def _verified_config(self, vm, path, *, offline=True):

        m = self.manager
        profile = m.profiles.get(vm["os_id"])

        if (
            not profile
            or not vm["disk"]["allocated"]
            or vm["disk"].get("disk_id") != vm["vm_id"]
            or vm["disk"].get("owner_id") != vm["owner_id"]
        ):
            raise VMError(
                "RECOVERY_REQUIRED",
                "Trusted metadata unavailable.",
            )

        path = m.disks._verify_file(path)

        m.hypervisor.verify_configuration(
            vm["vm_id"],
            path,
            vm["network_ref"],
            vm["mac"],
            vm["vnc"],
            profile,
        )

        if offline:

            m.disks.inspect_disk(
                vm["disk"],
                vm["owner_id"],
            )

        else:

            domain = m.hypervisor.get_domain(vm["vm_id"])

            if domain.isActive():

                label, enforcing = domain.securityLabel()

                if not label or not enforcing:
                    raise VMError(
                        "CONFINEMENT_REQUIRED",
                        "Guest confinement is not enforcing.",
                    )

        return m.hypervisor.get_configuration(vm["vm_id"])

    def _record_storage(self, vm):

        m = self.manager

        with m.store.transaction() as conn:

            rows = conn.execute(
                "SELECT payload FROM vm_events WHERE vm_id = ?",
                (vm["vm_id"],),
            ).fetchall()

            recorded = any(
                json.loads(row["payload"]).get("event_type")
                in {"storage_allocated", "storage_allocated_recovered"}
                for row in rows
            )

            m.store.save_vm(conn, vm)

            if not recorded:

                m.store.append_event(
                    conn,
                    vm,
                    "storage_allocated_recovered",
                    vm["state"],
                    vm["state"],
                    uncertain=True,
                    reconciliation={
                        "reason": "verified_overlay",
                    },
                )

    def _recover_pending(self, vm, actual, path):

        m = self.manager
        action = vm["pending_operation"]["action"]
        exists = os.path.lexists(path)

        if action == "create":

            if exists and not vm["disk"]["allocated"]:

                if actual not in {None, "stopped"}:
                    return False

                candidate = {
                    **vm["disk"],
                    "allocated": True,
                }

                disk = m.disks.inspect_disk(
                    candidate,
                    vm["owner_id"],
                )

                if disk["virtual_size_gib"] != vm["disk_gib"]:
                    return False

                vm["disk"] = disk

            if actual is None:

                if exists != bool(vm["disk"]["allocated"]):
                    return False

                if exists:

                    vm["disk"] = m.disks.inspect_disk(
                        vm["disk"],
                        vm["owner_id"],
                    )

                    self._record_storage(vm)

                self._commit(
                    vm,
                    "deleted",
                    "creation_aborted",
                    action=action,
                    retained=exists,
                )

                return True

            if actual == "stopped" and exists and vm["disk"]["allocated"]:

                config = self._verified_config(vm, path)

                if any(
                    config[k] != vm[k]
                    for k in ("vcpu", "ram_mib")
                ):
                    return False

                self._record_storage(vm)

                self._commit(
                    vm,
                    actual,
                    "creation_recovered",
                    action=action,
                )

                return True

        if action in {
            "start", "shutdown", "force_stop",
            "restart", "restart_start", "pause", "resume",
        }:

            recoverable = {
                "running",
                "paused",
                "stopped",
                "failed",
            }

            if action in {
                "shutdown",
                "force_stop",
                "restart",
            }:

                recoverable.add("stopping")

            if actual in recoverable and path.is_file():

                config = self._verified_config(
                    vm,
                    path,
                    offline=actual == "stopped",
                )

                if any(
                    config[k] != vm[k]
                    for k in ("vcpu", "ram_mib")
                ):
                    return False

                if config.get("state", actual) != actual:
                    return False

                # Record the observed intermediate state.
                # Never claim successful shutdown prematurely.
                # Force stop still requires separate authorization.

                self._commit(
                    vm,
                    actual,
                    "operation_reconciled",
                    action=action,
                )

                return True

        if action == "delete":

            if actual is None:

                self._commit(
                    vm,
                    "deleted",
                    "deletion_reconciled",
                    action=action,
                    storage_retained=True,
                )

                return True

            if actual == "stopped" and path.is_file():

                self._verified_config(vm, path)

                self._commit(
                    vm,
                    "stopped",
                    "deletion_interrupted",
                    action=action,
                )

                return True

        if action == "release_firmware":
            return False

        if action == "resize" and actual == "stopped" and exists:

            config = self._verified_config(vm, path)

            disk = m.disks.inspect_disk(
                vm["disk"],
                vm["owner_id"],
            )

            size = disk["virtual_size_gib"]

            if int(size) != size or size < vm["disk_gib"]:
                return False

            requested = (
                vm["pending_operation"].get("requested")
                or {}
            )

            for key, value in (
                ("disk_gib", int(size)),
                ("vcpu", config["vcpu"]),
                ("ram_mib", config["ram_mib"]),
            ):

                if value not in {
                    vm[key],
                    requested.get(key, vm[key]),
                }:
                    return False

            vm.update(
                vcpu=config["vcpu"],
                ram_mib=config["ram_mib"],
                disk_gib=int(size),
                disk=disk,
            )

            self._commit(
                vm,
                actual,
                "allocation_reconciled",
                action=action,
            )

            return True

        if action == "release_storage" and actual is None:

            if vm.get("firmware_cleanup_pending"):
                return False

            confirmed = getattr(
                m.disks,
                "confirmed_release",
                lambda *_: False,
            )

            if confirmed(vm["disk"], vm["owner_id"]):

                vm["disk"].update(
                    allocated=False,
                    physical_size_bytes=0,
                )

                self._commit(
                    vm,
                    "deleted",
                    "storage_released",
                    action=action,
                )

                return True

            if exists:

                m.disks.inspect_disk(vm["disk"], vm["owner_id"])

                self._commit(
                    vm,
                    "deleted",
                    "release_interrupted",
                    action=action,
                )

                return True

        return False

    def reconcile(self, *, continuous=False, max_gap_seconds=30):

        m = self.manager

        report = {
            k: []
            for k in (
                "reconciled",
                "pending_operations",
                "missing_domains",
                "missing_disks",
                "orphan_domains",
                "orphan_disks",
                "firmware_cleanup",
                "errors",
            )
        }

        report["timestamp"] = utc_now()

        with m.operation_lock():

            try:

                observations = self._apply_observations(report)

                records, corrupt_ids = m.store.recovery_inventory()

                for vm_id in corrupt_ids:
                    report["errors"].append({
                        "vm_id": vm_id,
                        "code": "CORRUPT_VM_PAYLOAD",
                    })

            except Exception:

                report["errors"].append(
                    "METADATA_INVENTORY_FAILED"
                )

                return report

            continuous = (
                continuous
                and not observations
                and not report["errors"]
                and not report.get("quarantined_observations")
            )

            valid_records = []
            known = set(corrupt_ids)

            for vm in records:

                if (
                    isinstance(vm, dict)
                    and isinstance(vm.get("vm_id"), str)
                ):
                    known.add(vm["vm_id"])

                if self._valid_vm(vm):

                    valid_records.append(vm)

                else:

                    report["errors"].append({
                        "vm_id": (
                            vm.get("vm_id")
                            if isinstance(vm, dict)
                            else None
                        ),
                        "code": "METADATA_RECOVERY_REQUIRED",
                    })

            records = valid_records
            continuous = continuous and not report["errors"]
            known_disks = set()

            try:

                domains = m.hypervisor.list_domains()

                for domain in domains:

                    vm_id = domain.UUIDString()

                    if (
                        domain.name() == f"vm-{vm_id}"
                        and vm_id not in known
                    ):
                        report["orphan_domains"].append(vm_id)

            except Exception:

                report["errors"].append(
                    "DOMAIN_INVENTORY_FAILED"
                )

                return report

            for vm in records:

                vm_id = vm["vm_id"]

                path = m.disks._disk_path(
                    vm["owner_id"],
                    vm_id,
                )

                if (
                    vm["disk"]["allocated"]
                    or vm.get("pending_operation")
                ):
                    known_disks.add(path)

                if vm["disk"]["allocated"] and not path.is_file():
                    report["missing_disks"].append(vm_id)

                if vm.get("firmware_cleanup_pending"):
                    report["firmware_cleanup"].append(vm_id)

                if (
                    vm["state"] == "deleted"
                    and not vm.get("pending_operation")
                ):
                    continue

                try:

                    try:

                        actual = m.hypervisor.get_state(vm_id)

                    except VMError as exc:

                        if exc.code != "NOT_FOUND":
                            raise

                        actual = None

                    if vm.get("pending_operation"):

                        if self._recover_pending(vm, actual, path):
                            report["reconciled"].append(vm_id)

                        else:
                            report["pending_operations"].append(vm_id)

                        continue

                    if actual is None:
                        report["missing_domains"].append(vm_id)
                        continue

                    if actual not in {
                        "running", "paused", "stopped",
                        "stopping", "failed",
                    }:
                        report["errors"].append("UNKNOWN_DOMAIN_STATE")
                        continue

                    previous = vm["state"]
                    now = utc_now()
                    runtime = vm["runtime"]
                    last = runtime.get("last_observed_at")

                    elapsed = m.runtime.elapsed(last, now)

                    confirmed = (
                        continuous
                        and previous == actual
                        and runtime.get("last_state") == actual
                        and vm["disk"]["allocated"]
                        and path.is_file()
                        and 0 < elapsed <= max_gap_seconds
                    )

                    if actual in {"running", "paused"} and vm["disk"]["allocated"]:

                        try:

                            verified = self._verified_config(
                                vm,
                                path,
                                offline=False,
                            )

                            if any(
                                verified[k] != vm[k]
                                for k in ("vcpu", "ram_mib")
                            ):
                                raise VMError(
                                    "CONFIG_MISMATCH",
                                    "Allocation changed.",
                                )

                        except Exception:

                            confirmed = False

                            report["errors"].append({
                                "vm_id": vm_id,
                                "code": "LIVE_CONFIGURATION_REVIEW_REQUIRED",
                            })

                    before = m.runtime.get_runtime(runtime)

                    m.runtime.observe(
                        runtime,
                        actual,
                        now,
                        continuity_confirmed=confirmed,
                    )

                    after = m.runtime.get_runtime(runtime)

                    delta_running = round(
                        after["running_seconds"] - before["running_seconds"],
                        3,
                    )

                    delta_paused = round(
                        after["paused_seconds"] - before["paused_seconds"],
                        3,
                    )

                    vm.update(
                        state=actual,
                        updated_at=now,
                    )

                    with m.store.transaction() as conn:

                        m.store.save_vm(conn, vm)

                        if previous != actual:

                            m.store.append_event(
                                conn,
                                vm,
                                "state_reconciled",
                                previous,
                                actual,
                                occurred_at=now,
                                uncertain=True,
                                reconciliation={
                                    "reason": "periodic_state_check",
                                    "usage": after,
                                },
                            )

                        elif confirmed and (
                            delta_running > 0
                            or delta_paused > 0
                        ):

                            m.store.append_event(
                                conn,
                                vm,
                                "usage_checkpoint",
                                actual,
                                actual,
                                occurred_at=now,
                                uncertain=False,
                                reconciliation={
                                    "reason": "confirmed_periodic_observation",
                                    "usage": after,
                                    "interval": {
                                        "from": last,
                                        "to": now,
                                        "running_seconds": delta_running,
                                        "paused_seconds": delta_paused,
                                    },
                                },
                            )

                            report.setdefault(
                                "usage_checkpoints",
                                [],
                            ).append(vm_id)

                    if previous != actual:

                        m.monitor.reset_cpu_sample(vm_id)

                        report["reconciled"].append(vm_id)

                except Exception:

                    report["errors"].append({
                        "vm_id": vm_id,
                        "code": "RECONCILIATION_FAILED",
                    })

            for owner in m.disks.instances.iterdir():

                if owner.is_symlink() or not owner.is_dir():
                    continue

                for directory in owner.iterdir():

                    if directory.is_symlink() or not directory.is_dir():
                        continue

                    path = directory / "disk.qcow2"

                    if (
                        os.path.lexists(path)
                        and path not in known_disks
                    ):

                        report["orphan_disks"].append({
                            "owner_directory": owner.name,
                            "vm_directory": directory.name,
                        })

        return report
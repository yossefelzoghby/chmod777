"""Two-phase authorized lab probe. Never reboots the host itself."""

import argparse
import json
import os
import stat
import tempfile

from pathlib import Path
from uuid import uuid4

from .event_store import utc_now
from .recovery_manager import RecoveryManager
from .validators import VMError, validate_uuid


def boot_id():

    return validate_uuid(
        Path(
            "/proc/sys/kernel/random/boot_id"
        ).read_text().strip()
    )


def sync_directory(path):

    fd = os.open(
        path,
        os.O_RDONLY | os.O_DIRECTORY,
    )

    try:
        os.fsync(fd)

    finally:
        os.close(fd)


def save_marker(path, record):

    fd, temp = tempfile.mkstemp(
        prefix=".reboot-probe-",
        dir=path.parent,
    )

    try:

        with os.fdopen(
            fd,
            "w",
            encoding="utf-8",
        ) as stream:

            json.dump(
                record,
                stream,
                allow_nan=False,
            )

            stream.flush()

            os.fsync(stream.fileno())

        os.replace(temp, path)

        sync_directory(path.parent)

    finally:

        if os.path.lexists(temp):
            os.unlink(temp)


def load_marker(path, owner):

    fd = os.open(
        path,
        os.O_RDONLY | os.O_NOFOLLOW,
    )

    try:

        info = os.fstat(fd)

        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_mode & 0o077
        ):
            raise VMError(
                "INVALID_PROBE",
                "Probe record is not private.",
            )

        with os.fdopen(
            fd,
            "r",
            encoding="utf-8",
            closefd=False,
        ) as stream:

            record = json.load(stream)

    finally:

        os.close(fd)

    if (
        not isinstance(record, dict)
        or record.get("owner_id") != owner.actor_id
        or record.get("stage") not in {
            "prepared",
            "running_before_reboot",
            "verified",
        }
    ):
        raise VMError(
            "INVALID_PROBE",
            "Probe identity does not match.",
        )

    if record["stage"] != "prepared":

        if (
            type(record.get("disk_inode")) is not int
            or record["disk_inode"] <= 0
        ):
            raise VMError(
                "INVALID_PROBE",
                "Probe disk identity is invalid.",
            )

    for key in ("vm_id", "host_boot_id"):

        if validate_uuid(record[key]) != record[key]:
            raise VMError(
                "INVALID_PROBE",
                "Probe identity is invalid.",
            )

    return record


def before(manager, owner, settings, marker):

    if os.path.lexists(marker):
        raise VMError(
            "PROBE_EXISTS",
            "Verify or clean up the existing probe first.",
        )

    config = dict(settings["demo_vm"])

    config.update(
        vm_id=str(uuid4()),
        name="Host-Reboot-Probe",
        start=False,
    )

    record = {
        "stage": "prepared",
        "vm_id": config["vm_id"],
        "owner_id": owner.actor_id,
        "host_boot_id": boot_id(),
        "created_at": utc_now(),
    }

    # Persist identity before creating real resources.

    save_marker(marker, record)

    vm = manager.create_vm(
        config,
        owner,
    )

    manager.start_vm(
        vm["vm_id"],
        owner,
    )

    manager._verify_domain(
        manager._get_vm(
            vm["vm_id"],
            owner,
        )
    )

    if manager.hypervisor.get_state(vm["vm_id"]) != "running":

        raise VMError(
            "STATE_UNCONFIRMED",
            "Running domain not confirmed.",
        )

    path = manager.disks.get_internal_path(
        vm["disk"],
        owner.actor_id,
    )

    record.update(
        stage="running_before_reboot",
        disk_inode=path.stat().st_ino,
        before_state="running",
        before_at=utc_now(),
    )

    save_marker(
        marker,
        record,
    )

    print(
        json.dumps(record, indent=2)
    )

    print(
        "Ready for a separately authorized manual host reboot."
    )

    print(
        "No reboot was performed by this tool."
    )


def after(manager, owner, marker):

    record = load_marker(
        marker,
        owner,
    )

    if record["stage"] != "running_before_reboot":
        raise VMError(
            "PROBE_NOT_READY",
            "Probe is not awaiting a reboot.",
        )

    current_boot = boot_id()

    if current_boot == record["host_boot_id"]:
        raise VMError(
            "REBOOT_UNCONFIRMED",
            "Host boot ID has not changed.",
        )

    report = RecoveryManager(
        manager
    ).reconcile(
        continuous=False
    )

    vm_id = record["vm_id"]

    vm = manager._get_vm(
        vm_id,
        owner,
    )

    if vm.get("name") != "Host-Reboot-Probe":
        raise VMError(
            "INVALID_PROBE",
            "Domain is not the dedicated probe.",
        )

    if vm.get("pending_operation"):
        raise VMError(
            "RECOVERY_REQUIRED",
            "Probe requires manual recovery.",
        )

    path = manager.disks.get_internal_path(
        vm["disk"],
        owner.actor_id,
    )

    if path.stat().st_ino != record["disk_inode"]:

        raise VMError(
            "DISK_IDENTITY_MISMATCH",
            "Probe disk identity changed.",
        )

    observed = manager.hypervisor.get_state(vm_id)

    if vm["state"] != observed:

        raise VMError(
            "RECONCILIATION_REQUIRED",
            "Actual and stored states differ.",
        )

    if observed == "stopped":

        manager._verify_offline_disk(vm)

        manager.start_vm(
            vm_id,
            owner,
        )

    elif observed == "paused":

        manager.resume_vm(
            vm_id,
            owner,
        )

    elif observed != "running":

        raise VMError(
            "RECOVERY_REQUIRED",
            "Probe domain could not be restored.",
        )

    manager._verify_domain(
        manager._get_vm(
            vm_id,
            owner,
        )
    )

    if manager.hypervisor.get_state(vm_id) != "running":

        raise VMError(
            "STATE_UNCONFIRMED",
            "Post-reboot activation not confirmed.",
        )

    record.update(
        stage="verified",
        after_host_boot_id=current_boot,
        recovered_from_state=observed,
        after_state="running",
        after_at=utc_now(),

        usage=manager.get_vm_details(
            vm_id,
            owner,
        )["usage"],
    )

    save_marker(
        marker,
        record,
    )

    print(
        json.dumps(
            {
                "probe": record,
                "reconciliation": report,
            },
            indent=2,
        )
    )

    print(
        "Host reboot, retained disk identity and domain recovery verified."
    )

    print(
        "Guest OS boot must be verified separately through SSH."
    )


def cleanup(manager, owner, marker):

    record = load_marker(
        marker,
        owner,
    )

    vm_id = record["vm_id"]

    RecoveryManager(
        manager
    ).reconcile(
        continuous=False
    )

    try:

        vm = manager.get_vm_details(
            vm_id,
            owner,
        )

    except VMError as exc:

        if exc.code != "NOT_FOUND":
            raise

        # Do not automatically delete unknown resources.

        try:
            manager.hypervisor.get_domain(vm_id)

        except VMError as domain_error:

            if domain_error.code != "NOT_FOUND":
                raise

        else:

            raise VMError(
                "RECOVERY_REQUIRED",
                "Unregistered probe domain exists.",
            )

        path = manager.disks._disk_path(
            owner.actor_id,
            vm_id,
        )

        if os.path.lexists(path):

            raise VMError(
                "RECOVERY_REQUIRED",
                "Unregistered probe disk exists.",
            )

    else:

        if vm.get("name") != "Host-Reboot-Probe":

            raise VMError(
                "INVALID_PROBE",
                "Domain is not the dedicated probe.",
            )

        if vm["recovery_required"]:

            raise VMError(
                "RECOVERY_REQUIRED",
                "Probe cleanup needs reconciliation.",
            )

        if vm["state"] in {
            "running",
            "paused",
            "stopping",
        }:

            manager.force_stop_vm(
                vm_id,
                owner,
            )

        released = manager.delete_vm(
            vm_id,
            owner,
            retain_disk=False,
        )

        if (
            released["state"] != "deleted"
            or released["disk"]["allocated"]
        ):

            raise VMError(
                "RELEASE_UNCONFIRMED",
                "Probe cleanup not confirmed.",
            )

    marker.unlink()

    sync_directory(marker.parent)

    print("Probe cleanup confirmed.")


def main():

    import fcntl

    from .standalone_real_demo import load_manager

    parser = argparse.ArgumentParser(
        description="Authorized real host reboot probe"
    )

    parser.add_argument(
        "--settings",
        required=True,
    )

    parser.add_argument(
        "phase",
        choices=[
            "before",
            "after",
            "cleanup",
        ],
    )

    parser.add_argument(
        "--confirm",
        action="store_true",
    )

    args = parser.parse_args()

    if (
        os.getenv("AUTHORIZED_KVM_LAB") != "YES"
        or not args.confirm
    ):

        parser.error(
            "Explicit authorized lab and --confirm are required."
        )

    manager, owner, settings = load_manager(
        args.settings
    )

    try:

        if not manager.health_check()["ready_for_real_tests"]:

            raise VMError(
                "HOST_NOT_READY",
                "Real KVM environment is not ready.",
            )

        directory = (
            Path(settings["storage_root"])
            / "runtime"
        )

        if (
            not directory.is_dir()
            or directory.resolve() != directory
        ):

            raise VMError(
                "INVALID_PROBE",
                "Runtime directory is not trusted.",
            )

        marker = directory / "host_reboot_probe.json"

        lock = directory / "host_reboot_probe.lock"

        fd = os.open(
            lock,
            os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW,
            0o600,
        )

        try:

            fcntl.flock(
                fd,
                fcntl.LOCK_EX,
            )

            if args.phase == "before":

                before(
                    manager,
                    owner,
                    settings,
                    marker,
                )

            elif args.phase == "after":

                after(
                    manager,
                    owner,
                    marker,
                )

            else:

                cleanup(
                    manager,
                    owner,
                    marker,
                )

        finally:

            os.close(fd)

    except VMError as exc:

        parser.exit(
            1,
            f"{exc.code}: {exc.message}\n",
        )

    finally:

        manager.hypervisor.close()


if __name__ == "__main__":
    main()
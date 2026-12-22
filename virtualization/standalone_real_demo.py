import argparse
import json
import time
from pathlib import Path

from .validators import TrustedContext, VMError, validate_uuid
from .real_vm_manager import RealVMManager
from .recovery_manager import RecoveryManager
from .lifecycle_listener import LifecycleListener


def load_manager(settings_path, tenant="a"):
    settings = json.loads(
        Path(settings_path).read_text(encoding="utf-8")
    )

    if tenant not in {"a", "b"}:
        raise VMError("FORBIDDEN", "Unknown lab tenant.")

    owner_id = validate_uuid(
        settings[
            "lab_owner_id"
            if tenant == "a"
            else "lab_owner_b_id"
        ]
    )

    context = TrustedContext(
        actor_id=owner_id,
        active=True,
        permissions=frozenset({
            "host.metrics",
            "vm.force_stop",
        }),
    )

    def lab_context_provider(requested):
        # Synthetic local operator identity.
        # Never use as public authentication.

        if requested.actor_id != owner_id:
            raise VMError(
                "FORBIDDEN",
                "Unknown lab actor.",
            )

        return context

    manager = RealVMManager(
        db_path=settings["db_path"],
        approved_templates=settings["approved_templates"],
        approved_networks=settings["approved_networks"],
        storage_root=settings["storage_root"],
        context_provider=lab_context_provider,
    )

    return manager, context, settings


def main(argv=None):

    parser = argparse.ArgumentParser(
        description=(
            "chmod777 Real VM Lab "
            "(authorized operators only)"
        )
    )

    parser.add_argument("--settings", required=True)

    parser.add_argument(
        "--tenant",
        choices=["a", "b"],
        default="a",
    )

    parser.add_argument(
        "action",
        choices=[
            "health",
            "create",
            "list",
            "start",
            "shutdown",
            "force-stop",
            "restart",
            "pause",
            "resume",
            "delete",
            "release-storage",
            "details",
            "status",
            "metrics",
            "update",
            "host-metrics",
            "events",
            "reconcile",
            "listen",
        ],
    )

    parser.add_argument("--vm-id")

    parser.add_argument(
        "--retain-disk",
        action="store_true",
    )

    parser.add_argument(
        "--confirm",
        action="store_true",
    )

    parser.add_argument("--os-id")
    parser.add_argument("--name")
    parser.add_argument("--vcpu", type=int)
    parser.add_argument("--ram-mib", type=int)
    parser.add_argument("--disk-gib", type=int)

    parser.add_argument(
        "--no-ssh",
        action="store_true",
    )

    parser.add_argument(
        "--no-vnc",
        action="store_true",
    )

    parser.add_argument(
        "--samples",
        type=int,
    )

    parser.add_argument(
        "--interval",
        type=float,
    )

    args = parser.parse_args(argv)

    vm_actions = {
        "start",
        "shutdown",
        "force-stop",
        "restart",
        "pause",
        "resume",
        "delete",
        "release-storage",
        "details",
        "status",
        "metrics",
        "update",
    }

    resource_fields = (
        "name",
        "vcpu",
        "ram_mib",
        "disk_gib",
    )

    changes = {
        key: getattr(args, key)
        for key in resource_fields
        if getattr(args, key) is not None
    }

    if args.action in vm_actions and not args.vm_id:
        parser.error(
            "--vm-id is required for this action."
        )

    if args.vm_id is not None:

        if args.action not in vm_actions | {"create"}:
            parser.error(
                "--vm-id is not supported for this action."
            )

        try:
            args.vm_id = validate_uuid(args.vm_id)

        except VMError:
            parser.error("Invalid VM UUID.")

    if args.action in {
        "delete",
        "force-stop",
        "release-storage",
        "update",
    }:

        if not args.confirm:
            parser.error(
                "Explicit --confirm is required."
            )

    if args.retain_disk and args.action != "delete":
        parser.error(
            "--retain-disk requires delete."
        )

    if changes and args.action not in {"create", "update"}:
        parser.error(
            "Resource options require create or update."
        )

    if args.action == "update" and not changes:
        parser.error(
            "Specify at least one resource to update."
        )

    if (
        args.os_id is not None
        or args.no_ssh
        or args.no_vnc
    ) and args.action != "create":

        parser.error(
            "OS and console options require create."
        )

    if args.action != "metrics" and (
        args.samples is not None
        or args.interval is not None
    ):

        parser.error(
            "Sampling options require metrics."
        )

    samples = (
        args.samples
        if args.samples is not None
        else 1
    )

    interval = (
        args.interval
        if args.interval is not None
        else 1.0
    )

    if not 1 <= samples <= 10 or not 0.2 <= interval <= 10:
        parser.error(
            "Use 1-10 samples and an interval "
            "of 0.2-10 seconds."
        )

    manager = None

    try:

        manager, context, settings = load_manager(
            args.settings,
            args.tenant,
        )

        actions = {
            "start": manager.start_vm,
            "shutdown": manager.shutdown_vm,
            "force-stop": manager.force_stop_vm,
            "restart": manager.restart_vm,
            "pause": manager.pause_vm,
            "resume": manager.resume_vm,
            "details": manager.get_vm_details,
            "status": manager.get_vm_status,
            "release-storage": manager.release_storage,
        }

        if args.action == "health":

            result = manager.health_check()

        elif args.action == "create":

            config = dict(
                settings[
                    "demo_vm"
                    if args.tenant == "a"
                    else "demo_vm_b"
                ]
            )

            config.update(changes)

            for key in ("os_id", "vm_id"):

                value = getattr(args, key)

                if value is not None:
                    config[key] = value

            if args.no_ssh:
                config["ssh"] = False

            if args.no_vnc:
                config["vnc"] = False

            result = manager.create_vm(
                config,
                context,
            )

        elif args.action == "update":

            result = manager.update_vm_resources(
                args.vm_id,
                changes,
                context,
            )

        elif args.action == "list":

            result = manager.list_vms(context)

        elif args.action == "host-metrics":

            result = manager.get_host_metrics(context)

        elif args.action == "metrics":

            observations = []

            for index in range(samples):

                if index:
                    time.sleep(interval)

                observations.append(
                    manager.get_vm_metrics(
                        args.vm_id,
                        context,
                    )
                )

            result = (
                observations[0]
                if samples == 1
                else observations
            )

        elif args.action == "events":

            # Internal outbox, not a tenant-facing endpoint.

            result = manager.get_pending_events()

        elif args.action == "reconcile":

            result = RecoveryManager(
                manager
            ).reconcile()

        elif args.action == "listen":

            LifecycleListener(
                manager
            ).run()

            return

        elif args.action == "delete":

            result = manager.delete_vm(
                args.vm_id,
                context,
                retain_disk=args.retain_disk,
            )

        else:

            result = actions[args.action](
                args.vm_id,
                context,
            )

        print(
            json.dumps(
                result,
                indent=2,
                allow_nan=False,
            )
        )

    except VMError as exc:

        parser.exit(
            1,
            f"{exc.code}: {exc.message}\n",
        )

    finally:

        if manager is not None:
            manager.hypervisor.close()


if __name__ == "__main__":

    main()
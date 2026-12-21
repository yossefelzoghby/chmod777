import os
import time
import pytest

from uuid import uuid4

from virtualization.validators import (
    TrustedContext,
    VMError,
)

from virtualization.real_runtime_tracker import (
    RealRuntimeTracker,
)

from virtualization.standalone_real_demo import (
    load_manager,
)


def test_real_runtime_initialization():

    tracker = RealRuntimeTracker()

    runtime = tracker.initialize()

    assert runtime["running_since"] is None

    assert runtime[
        "accumulated_running_seconds"
    ] == 0


def test_confirmed_runtime():

    tracker = RealRuntimeTracker()

    runtime = tracker.initialize()

    tracker.observe(
        runtime,
        "running",
        "2026-01-01T10:00:00+00:00",
    )

    tracker.observe(
        runtime,
        "stopped",
        "2026-01-01T10:01:00+00:00",
        continuity_confirmed=True,
    )

    usage = tracker.get_runtime(
        runtime
    )

    assert usage["running_seconds"] == 60

    assert usage["simulated"] is False


def test_uncertain_runtime():

    tracker = RealRuntimeTracker()

    runtime = tracker.initialize()

    tracker.observe(
        runtime,
        "running",
        "2026-01-01T10:00:00+00:00",
    )

    tracker.observe(
        runtime,
        "stopped",
        "2026-01-01T10:05:00+00:00",
        continuity_confirmed=False,
    )

    usage = tracker.get_runtime(
        runtime
    )

    assert usage["uncertain_seconds"] == 300

    assert usage["running_seconds"] == 0


@pytest.fixture(scope="module")
def engine():

    if os.getenv("RUN_REAL_VM_TESTS") != "1":

        pytest.skip(
            "Real KVM tests are disabled."
        )

    settings_path = os.environ.get(
        "VIRTUALIZATION_LAB_SETTINGS"
    )

    if not settings_path:

        pytest.fail(
            "Lab settings are required."
        )

    manager, context, settings = load_manager(
        settings_path
    )

    yield manager, context, settings

    manager.hypervisor.close()


@pytest.fixture
def real_vm(engine):

    manager, context, settings = engine

    config = dict(
        settings["demo_vm"]
    )

    config["name"] = (
        "integration-test"
    )

    config["vm_id"] = str(uuid4())

    config["start"] = False

    vm = manager.create_vm(
        config,
        context,
    )

    vm_id = vm["vm_id"]

    yield vm_id

    details = manager.get_vm_details(
        vm_id,
        context,
    )

    if details["recovery_required"]:

        pytest.fail(
            f"Recovery required for test VM {vm_id}"
        )

    if details["state"] == "paused":

        manager.resume_vm(
            vm_id,
            context,
        )

    if manager.get_vm_status(
        vm_id,
        context,
    )["state"] == "running":

        manager.shutdown_vm(
            vm_id,
            context,
        )

    manager.delete_vm(
        vm_id,
        context,
        retain_disk=False,
    )


def test_real_connection(engine):

    manager, _, _ = engine

    health = manager.health_check()

    assert health["mode"] == "real"

    assert health["hypervisor"]["connected"]


def test_host_metrics(engine):

    manager, context, _ = engine

    metrics = manager.get_host_metrics(
        context
    )

    assert metrics["simulated"] is False

    assert metrics["total_ram_mib"] > 0

    assert metrics["total_disk_gib"] > 0


def test_real_domain_creation(
    engine,
    real_vm,
):

    manager, context, _ = engine

    status = manager.get_vm_status(
        real_vm,
        context,
    )

    assert status["state"] == "stopped"

    assert status["simulated"] is False

    domain = manager.hypervisor.get_domain(
        real_vm
    )

    assert domain.UUIDString() == real_vm


def test_real_disk_exists(
    engine,
    real_vm,
):

    manager, context, _ = engine

    vm = manager._get_vm(
        real_vm,
        context,
    )

    path = manager.disks.get_internal_path(
        vm["disk"],
        vm["owner_id"],
    )

    assert path.is_file()

    info = manager.disks.inspect_disk(
        vm["disk"],
        vm["owner_id"],
    )

    assert info["format"] == "qcow2"

    assert info["physical_size_bytes"] > 0


def test_start_and_shutdown(
    engine,
    real_vm,
):

    manager, context, _ = engine

    manager.start_vm(
        real_vm,
        context,
    )

    assert manager.get_vm_status(
        real_vm,
        context,
    )["state"] == "running"

    manager.shutdown_vm(
        real_vm,
        context,
    )

    assert manager.get_vm_status(
        real_vm,
        context,
    )["state"] == "stopped"


def test_pause_resume(
    engine,
    real_vm,
):

    manager, context, _ = engine

    manager.start_vm(
        real_vm,
        context,
    )

    manager.pause_vm(
        real_vm,
        context,
    )

    assert manager.get_vm_status(
        real_vm,
        context,
    )["state"] == "paused"

    manager.resume_vm(
        real_vm,
        context,
    )

    assert manager.get_vm_status(
        real_vm,
        context,
    )["state"] == "running"


def test_restart(
    engine,
    real_vm,
):

    manager, context, _ = engine

    manager.start_vm(
        real_vm,
        context,
    )

    manager.restart_vm(
        real_vm,
        context,
    )

    assert manager.get_vm_status(
        real_vm,
        context,
    )["state"] == "running"


def test_real_vm_metrics(
    engine,
    real_vm,
):

    manager, context, _ = engine

    manager.start_vm(
        real_vm,
        context,
    )

    manager.get_vm_metrics(
        real_vm,
        context,
    )

    time.sleep(1)

    metrics = manager.get_vm_metrics(
        real_vm,
        context,
    )

    assert metrics["simulated"] is False

    assert metrics["state"] == "running"

    assert metrics["cpu_usage_percent"] is not None


def test_invalid_vm_id(engine):

    manager, context, _ = engine

    with pytest.raises(VMError):

        manager.get_vm_details(
            "invalid-id",
            context,
        )


def test_invalid_hardware(engine):

    manager, context, settings = engine

    config = dict(
        settings["demo_vm"]
    )

    config["vcpu"] = -5

    with pytest.raises(VMError):

        manager.create_vm(
            config,
            context,
        )


def test_unapproved_network(engine):

    manager, context, settings = engine

    config = dict(
        settings["demo_vm"]
    )

    config["network_id"] = str(uuid4())

    with pytest.raises(VMError) as error:

        manager.create_vm(
            config,
            context,
        )

    assert error.value.code == "NETWORK_FORBIDDEN"


def test_unapproved_template(engine):

    manager, context, settings = engine

    config = dict(
        settings["demo_vm"]
    )

    config["os_id"] = "unknown-os"

    with pytest.raises(VMError) as error:

        manager.create_vm(
            config,
            context,
        )

    assert error.value.code == "TEMPLATE_NOT_APPROVED"


def test_unauthorized_actor(
    engine,
    real_vm,
):

    manager, _, _ = engine

    other_user = TrustedContext(
        actor_id=str(uuid4()),
        active=True,
    )

    with pytest.raises(
        (VMError, PermissionError)
    ):

        manager.get_vm_details(
            real_vm,
            other_user,
        )


def test_disk_expansion(
    engine,
    real_vm,
):

    manager, context, _ = engine

    vm = manager.get_vm_details(
        real_vm,
        context,
    )

    new_size = vm["disk_gib"] + 1

    updated = manager.update_vm_resources(
        real_vm,
        {
            "disk_gib": new_size,
        },
        context,
    )

    assert updated["disk_gib"] == new_size


def test_real_events(
    engine,
    real_vm,
):

    manager, context, _ = engine

    events = manager.get_pending_events(
        limit=1000
    )

    matching = [
        event for event in events
        if event["resource_id"] == real_vm
    ]

    assert matching

    assert all(
        event["simulated"] is False
        for event in matching
    )

    assert len({
        event["event_id"]
        for event in matching
    }) == len(matching)


def test_storage_retention_and_release(
    engine,
):

    manager, context, settings = engine

    config = dict(
        settings["demo_vm"]
    )

    config["vm_id"] = str(uuid4())

    config["start"] = False

    vm = manager.create_vm(
        config,
        context,
    )

    vm_id = vm["vm_id"]

    retained = manager.delete_vm(
        vm_id,
        context,
        retain_disk=True,
    )

    assert retained["disk"]["allocated"]

    released = manager.release_storage(
        vm_id,
        context,
    )

    assert not released["disk"]["allocated"]
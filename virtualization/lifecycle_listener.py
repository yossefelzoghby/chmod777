import logging
import threading
import time

from .event_store import utc_now
from .recovery_manager import RecoveryManager

LOG = logging.getLogger(__name__)
_EVENT_LOOP_LOCK = threading.Lock()
_EVENT_LOOP_REGISTERED = False


class LifecycleListener:
    """One libvirt default event loop per process; durable observations."""

    def __init__(self, manager, reconcile_interval=10):
        if type(reconcile_interval) not in (int, float) or not 1 <= reconcile_interval <= 60:
            raise ValueError("Reconciliation interval must be 1-60 seconds.")

        self.manager = manager
        self.libvirt = manager.hypervisor.libvirt
        self.recovery = RecoveryManager(manager)
        self.reconcile_interval = reconcile_interval
        self.stop_event = threading.Event()
        self.gap_detected = threading.Event()
        self.connected = threading.Event()
        self.dirty = threading.Event()
        self._signal_lock = threading.RLock()
        self.thread = None

    def _mark(self, *, gap=False, dirty=False, connected=None):
        with self._signal_lock:
            if gap:
                self.gap_detected.set()

            if dirty:
                self.dirty.set()

            if connected is not None:
                if connected:
                    self.connected.set()
                else:
                    self.connected.clear()

    def _take_signals(self):
        with self._signal_lock:
            result = (
                self.dirty.is_set(),
                self.gap_detected.is_set(),
                self.connected.is_set(),
            )

            self.dirty.clear()
            self.gap_detected.clear()

            return result

    def _callback(self, connection, domain, event, detail, opaque):
        try:
            vm_id = domain.UUIDString()

            if domain.name() != f"vm-{vm_id}":
                return

            events = {
                "VIR_DOMAIN_EVENT_DEFINED": ("defined", None),
                "VIR_DOMAIN_EVENT_UNDEFINED": ("undefined", None),
                "VIR_DOMAIN_EVENT_STARTED": ("started", "running"),
                "VIR_DOMAIN_EVENT_RESUMED": ("resumed", "running"),
                "VIR_DOMAIN_EVENT_SUSPENDED": ("suspended", "paused"),
                "VIR_DOMAIN_EVENT_STOPPED": ("stopped", "stopped"),
                "VIR_DOMAIN_EVENT_SHUTDOWN": ("shutdown", "stopping"),
                "VIR_DOMAIN_EVENT_CRASHED": ("crashed", "failed"),
            }

            kind, state = next(
                (
                    value
                    for name, value in events.items()
                    if getattr(self.libvirt, name, None) == event
                ),
                ("other", None),
            )

            if kind == "stopped" and detail == getattr(
                self.libvirt,
                "VIR_DOMAIN_EVENT_STOPPED_CRASHED",
                None,
            ):
                kind = "crashed"

            observed_at = utc_now()

            with self._signal_lock:
                self.recovery.record_observation({
                    "vm_id": vm_id,
                    "event": int(event),
                    "detail": int(detail),
                    "event_kind": kind,
                    "state": state,
                    "observed_at": observed_at,
                })

                self.dirty.set()

        except Exception:
            self._mark(gap=True)
            LOG.warning("Lifecycle observation could not be persisted.")

    @staticmethod
    def _timer_callback(timer, opaque):
        pass

    def _event_loop(self):
        global _EVENT_LOOP_REGISTERED

        if not _EVENT_LOOP_LOCK.acquire(blocking=False):
            LOG.error("A libvirt event loop already exists in this process.")

            self._mark(
                gap=True,
                connected=False,
            )

            self.stop_event.set()
            return

        libvirt = self.libvirt
        timer_id = None

        try:
            if not _EVENT_LOOP_REGISTERED:
                libvirt.virEventRegisterDefaultImpl()
                _EVENT_LOOP_REGISTERED = True

            timer_id = libvirt.virEventAddTimeout(
                500,
                self._timer_callback,
                None,
            )

            while not self.stop_event.is_set():
                connection = None
                callback_id = None

                try:
                    connection = libvirt.open("qemu:///system")

                    if connection is None:
                        raise RuntimeError("Libvirt unavailable.")

                    callback_id = connection.domainEventRegisterAny(
                        None,
                        libvirt.VIR_DOMAIN_EVENT_ID_LIFECYCLE,
                        self._callback,
                        None,
                    )

                    self._mark(
                        gap=True,
                        connected=True,
                    )

                    while not self.stop_event.is_set():
                        if connection.isAlive() != 1:
                            raise RuntimeError("Libvirt disconnected.")

                        result = libvirt.virEventRunDefaultImpl()

                        if isinstance(result, int) and result < 0:
                            raise RuntimeError("Event loop failed.")

                except Exception:
                    LOG.warning("Lifecycle connection interrupted; retrying.")

                    self._mark(
                        gap=True,
                        connected=False,
                    )

                finally:
                    self._mark(
                        gap=True,
                        connected=False,
                    )

                    if connection is not None:
                        if callback_id is not None:
                            try:
                                connection.domainEventDeregisterAny(callback_id)

                            except Exception:
                                self._mark(gap=True)

                        try:
                            connection.close()

                        except Exception:
                            self._mark(gap=True)

                self.stop_event.wait(2)

        except Exception:
            LOG.error("Lifecycle event loop could not initialize.")
            self.stop_event.set()

        finally:
            self._mark(
                gap=True,
                connected=False,
            )

            try:
                if timer_id is not None:
                    libvirt.virEventRemoveTimeout(timer_id)

            except Exception:
                LOG.warning("Lifecycle timer cleanup failed.")

            finally:
                _EVENT_LOOP_LOCK.release()

    def start(self):
        with self._signal_lock:
            if self.thread and self.thread.is_alive():
                return

            self.stop_event.clear()

            self._mark(
                gap=True,
                connected=False,
            )

            self.thread = threading.Thread(
                target=self._event_loop,
                daemon=True,
                name="libvirt-lifecycle",
            )

            self.thread.start()

    def reconcile_once(self):
        changed, gap, connected = self._take_signals()

        try:
            report = self.recovery.reconcile(
                continuous=connected and not gap and not changed,
                max_gap_seconds=self.reconcile_interval * 2 + 5,
            )

            problems = (
                report["errors"]
                or report["pending_operations"]
                or report["missing_domains"]
                or report["missing_disks"]
                or report["orphan_domains"]
                or report["orphan_disks"]
                or report.get("quarantined_observations")
            )

            if problems:
                self._mark(gap=True)

                LOG.warning(
                    "Lifecycle reconciliation requires operator review."
                )

            return report

        except Exception:
            self._mark(gap=True)

            LOG.warning(
                "Lifecycle reconciliation failed; will retry."
            )

            return None

    def run(self):
        self.start()

        last = float("-inf")

        try:
            while not self.stop_event.is_set():
                now = time.monotonic()

                if (
                    self.dirty.is_set()
                    or now - last >= self.reconcile_interval
                ):
                    self.reconcile_once()

                    last = time.monotonic()

                self.stop_event.wait(0.5)

        finally:
            self.stop()

    def stop(self):
        self.stop_event.set()

        if (
            self.thread
            and self.thread is not threading.current_thread()
        ):
            self.thread.join(timeout=5)
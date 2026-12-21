import json

from uuid import uuid4

from .event_store import EventStore, utc_now
from .validators import VMError, validate_uuid


class RealEventStore(EventStore):
    """Real-only durable inventory and outbox."""

    def __init__(self, db_path):

        super().__init__(db_path)

        with self.transaction() as conn:

            conn.execute("""
                CREATE TABLE IF NOT EXISTS engine_metadata (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
            """)

            marker = conn.execute("""
                SELECT value FROM engine_metadata
                WHERE key = 'mode'
            """).fetchone()

            if marker is not None and marker["value"] != "real":
                raise RuntimeError(
                    "Incompatible database mode."
                )

            # Allow recovery of an existing real database
            # without accepting ambiguous legacy records.

            for table, key in (
                ("virtual_machines", "vm_id"),
                ("vm_events", "event_id"),
            ):

                rows = conn.execute(
                    f"SELECT {key}, payload FROM {table}"
                ).fetchall()

                for row in rows:

                    try:
                        value = json.loads(row["payload"])

                    except (ValueError, TypeError):
                        value = None

                    if (
                        isinstance(value, dict)
                        and value.get("simulated") is True
                    ):
                        raise RuntimeError(
                            "Mock records are forbidden "
                            "in the real database."
                        )

                    if marker is None:
                        self._decode(row, key)

            conn.execute("""
                INSERT OR IGNORE INTO engine_metadata
                (key, value)
                VALUES ('mode', 'real')
            """)

    @staticmethod
    def _decode(row, key):

        try:
            value = json.loads(row["payload"])

            if (
                not isinstance(value, dict)
                or value.get("simulated") is not False
                or value.get(key) != row[key]
                or validate_uuid(row[key]) != row[key]
            ):
                raise ValueError

            return value

        except (ValueError, TypeError, KeyError, VMError):
            raise VMError(
                "METADATA_RECOVERY_REQUIRED",
                "Stored virtualization metadata is invalid.",
            ) from None

    def save_vm(self, conn, vm):

        if vm.get("simulated") is not False:
            raise VMError(
                "INVALID_MODE",
                "Only real virtual machines are supported.",
            )

        if validate_uuid(vm["vm_id"]) != vm["vm_id"]:
            raise VMError(
                "INVALID_ID",
                "Invalid virtual machine identity.",
            )

        super().save_vm(conn, vm)

    def get_vm(self, conn, vm_id):

        row = conn.execute("""
            SELECT vm_id, payload
            FROM virtual_machines
            WHERE vm_id = ?
        """, (vm_id,)).fetchone()

        return (
            self._decode(row, "vm_id")
            if row
            else None
        )

    def list_vms(self, conn):

        rows = conn.execute("""
            SELECT vm_id, payload
            FROM virtual_machines
            ORDER BY vm_id
        """).fetchall()

        # Allocation and tenant-facing operations
        # must fail closed when metadata is corrupt.

        return [
            self._decode(row, "vm_id")
            for row in rows
        ]

    def recovery_inventory(self):
        """Report damaged rows without modifying raw evidence."""

        records = []
        invalid_ids = []

        with self.transaction() as conn:

            rows = conn.execute("""
                SELECT vm_id, payload
                FROM virtual_machines
                ORDER BY vm_id
            """).fetchall()

            for row in rows:

                try:
                    records.append(
                        self._decode(row, "vm_id")
                    )

                except VMError:
                    invalid_ids.append(
                        row["vm_id"]
                    )

        return records, invalid_ids

    def pending_events(self, limit=100):

        limit = max(
            1,
            min(int(limit), 1000),
        )

        with self.transaction() as conn:

            rows = conn.execute("""
                SELECT event_id, payload
                FROM vm_events
                WHERE acknowledged = 0
                ORDER BY sequence
                LIMIT ?
            """, (limit,)).fetchall()

            # Never silently discard damaged usage events.

            return [
                self._decode(row, "event_id")
                for row in rows
            ]

    def append_event(
        self,
        conn,
        vm,
        event_type,
        state_before,
        state_after,
        context=None,
        *,
        occurred_at=None,
        uncertain=False,
        reconciliation=None,
    ):

        if vm.get("simulated") is not False:
            raise RuntimeError(
                "Cannot emit a real event for a simulated VM."
            )

        event = {
            "event_id": str(uuid4()),
            "owner_id": vm["owner_id"],
            "resource_id": vm["vm_id"],
            "resource_type": "vm",
            "event_type": event_type,

            "occurred_at": occurred_at or utc_now(),

            "state_before": state_before,
            "state_after": state_after,

            "allocation": {
                "vcpu": vm["vcpu"],
                "ram_mib": vm["ram_mib"],

                "disk_gib": (
                    vm["disk_gib"]
                    if vm["disk"]["allocated"]
                    else 0
                ),
            },

            "source": "virtualization_real",
            "simulated": False,

            "uncertain": bool(uncertain),

            "reconciliation": reconciliation,

            "actor_id": (
                str(context.actor_id)
                if context is not None
                else None
            ),

            "audit_reason": (
                context.audit_reason
                if context is not None
                else ""
            ),
        }

        cursor = conn.execute("""
            INSERT INTO vm_events (
                event_id,
                vm_id,
                payload
            )
            VALUES (?, ?, ?)
        """, (
            event["event_id"],
            vm["vm_id"],
            json.dumps(event, allow_nan=False),
        ))

        event["source_sequence"] = cursor.lastrowid

        conn.execute("""
            UPDATE vm_events
            SET payload = ?
            WHERE event_id = ?
        """, (
            json.dumps(event, allow_nan=False),
            event["event_id"],
        ))

        return event
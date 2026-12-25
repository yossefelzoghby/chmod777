import json
import sqlite3

from contextlib import contextmanager
from pathlib import Path
from datetime import datetime, timezone
from uuid import uuid4


def utc_now():
    return datetime.now(timezone.utc).isoformat()


class EventStore:

    def __init__(self, db_path="storage/virtualization.db"):
        self.db_path = Path(db_path)

        self.db_path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        with self.transaction() as conn:

            conn.execute("""
                CREATE TABLE IF NOT EXISTS virtual_machines (
                    vm_id TEXT PRIMARY KEY,
                    payload TEXT NOT NULL
                )
            """)

            conn.execute("""
                CREATE TABLE IF NOT EXISTS vm_events (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_id TEXT UNIQUE NOT NULL,
                    vm_id TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    acknowledged INTEGER NOT NULL DEFAULT 0
                )
            """)

    @contextmanager
    def transaction(self):
        conn = sqlite3.connect(
            str(self.db_path),
            timeout=10,
        )

        conn.row_factory = sqlite3.Row

        try:
            conn.execute("BEGIN IMMEDIATE")

            yield conn

            conn.commit()

        except BaseException:
            conn.rollback()
            raise

        finally:
            conn.close()

    def save_vm(self, conn, vm):
        conn.execute("""
            INSERT INTO virtual_machines (vm_id, payload)
            VALUES (?, ?)
            ON CONFLICT(vm_id)
            DO UPDATE SET payload = excluded.payload
        """, (
            vm["vm_id"],
            json.dumps(vm),
        ))

    def get_vm(self, conn, vm_id):
        row = conn.execute("""
            SELECT payload
            FROM virtual_machines
            WHERE vm_id = ?
        """, (vm_id,)).fetchone()

        return json.loads(row["payload"]) if row else None

    def list_vms(self, conn):
        rows = conn.execute("""
            SELECT payload
            FROM virtual_machines
        """).fetchall()

        return [
            json.loads(row["payload"])
            for row in rows
        ]

    def append_event(
        self,
        conn,
        vm,
        event_type,
        state_before,
        state_after,
        context,
    ):
        event = {
            "event_id": str(uuid4()),
            "owner_id": vm["owner_id"],
            "resource_id": vm["vm_id"],
            "resource_type": "vm",
            "event_type": event_type,
            "occurred_at": utc_now(),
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
            "source": "virtualization_mock",
            "simulated": True,
            "actor_id": str(context.actor_id),
            "audit_reason": context.audit_reason,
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
            json.dumps(event),
        ))

        event["source_sequence"] = cursor.lastrowid

        conn.execute("""
            UPDATE vm_events
            SET payload = ?
            WHERE event_id = ?
        """, (
            json.dumps(event),
            event["event_id"],
        ))

        return event

    def pending_events(self, limit=100):
        limit = max(1, min(int(limit), 1000))

        with self.transaction() as conn:
            rows = conn.execute("""
                SELECT payload
                FROM vm_events
                WHERE acknowledged = 0
                ORDER BY sequence
                LIMIT ?
            """, (limit,)).fetchall()

            return [
                json.loads(row["payload"])
                for row in rows
            ]

    def acknowledge_event(self, event_id):
        with self.transaction() as conn:
            cursor = conn.execute("""
                UPDATE vm_events
                SET acknowledged = 1
                WHERE event_id = ?
            """, (event_id,))

            return cursor.rowcount > 0
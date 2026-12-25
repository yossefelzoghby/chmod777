from datetime import datetime, timezone


class RuntimeTracker:

    @staticmethod
    def now():
        return datetime.now(timezone.utc)

    def initialize(self):
        return {
            "running_since": None,
            "accumulated_running_seconds": 0.0,
            "paused_since": None,
            "accumulated_paused_seconds": 0.0,
        }

    @staticmethod
    def elapsed(start, end):
        if not start:
            return 0.0

        start_time = datetime.fromisoformat(start)

        return max(
            0.0,
            (end - start_time).total_seconds(),
        )

    def transition(
        self,
        runtime,
        previous_state,
        next_state,
        restart=False,
    ):
        now = self.now()

        if previous_state == next_state and not restart:
            return runtime

        if previous_state == "running":
            runtime["accumulated_running_seconds"] += self.elapsed(
                runtime["running_since"],
                now,
            )

            runtime["running_since"] = None

        if previous_state == "paused":
            runtime["accumulated_paused_seconds"] += self.elapsed(
                runtime["paused_since"],
                now,
            )

            runtime["paused_since"] = None

        if next_state == "running":
            runtime["running_since"] = now.isoformat()

        if next_state == "paused":
            runtime["paused_since"] = now.isoformat()

        return runtime

    def get_runtime(self, runtime):
        now = self.now()

        current_running = self.elapsed(
            runtime["running_since"],
            now,
        )

        current_paused = self.elapsed(
            runtime["paused_since"],
            now,
        )

        running = (
            runtime["accumulated_running_seconds"]
            + current_running
        )

        paused = (
            runtime["accumulated_paused_seconds"]
            + current_paused
        )

        return {
            "running_since": runtime["running_since"],
            "current_uptime_seconds": round(current_running, 3),
            "running_seconds": round(running, 3),
            "paused_seconds": round(paused, 3),
            "compute_reserved_seconds": round(
                running + paused,
                3,
            ),
            "simulated": True,
        }
from datetime import datetime, timezone


class RealRuntimeTracker:
    @staticmethod
    def now():
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def elapsed(start, end):
        if not start or not end:
            return 0.0
        return max(0.0, (
            datetime.fromisoformat(end) -
            datetime.fromisoformat(start)
        ).total_seconds())

    def initialize(self):
        return {
            "running_since": None,
            "paused_since": None,
            "session_since": None,
            "last_observed_at": None,
            "last_state": None,
            "accumulated_running_seconds": 0.0,
            "accumulated_paused_seconds": 0.0,
            "uncertain_seconds": 0.0,
            "uncertain_intervals": [],
        }

    def observe(
        self,
        runtime,
        state,
        observed_at=None,
        *,
        continuity_confirmed=False
    ):
        observed_at = observed_at or self.now()

        old_at = runtime.get("last_observed_at")
        old_state = runtime.get("last_state")

        if (
            old_at
            and datetime.fromisoformat(observed_at)
            < datetime.fromisoformat(old_at)
        ):
            return runtime

        seconds = self.elapsed(old_at, observed_at)

        if old_state in {"running", "paused"} and seconds:
            if continuity_confirmed:
                key = (
                    "accumulated_running_seconds"
                    if old_state == "running"
                    else "accumulated_paused_seconds"
                )

                runtime[key] += seconds

            else:
                runtime["uncertain_seconds"] += seconds

                runtime["uncertain_intervals"].append({
                    "from": old_at,
                    "to": observed_at,
                    "previous_state": old_state,
                    "observed_state": state,
                })

                runtime["uncertain_intervals"] = (
                    runtime["uncertain_intervals"][-100:]
                )

        active = state in {"running", "paused"}

        if active:
            if (
                old_state not in {"running", "paused"}
                or not continuity_confirmed
                or not runtime.get("session_since")
            ):
                runtime["session_since"] = observed_at

        else:
            runtime["session_since"] = None

        for target in ("running", "paused"):
            key = target + "_since"

            if state != target:
                runtime[key] = None

            elif (
                old_state != target
                or not continuity_confirmed
                or not runtime.get(key)
            ):
                runtime[key] = observed_at

        runtime["last_state"] = state
        runtime["last_observed_at"] = observed_at

        return runtime

    def get_runtime(self, runtime):
        running = runtime["accumulated_running_seconds"]
        paused = runtime["accumulated_paused_seconds"]
        observed = runtime["last_observed_at"]

        return {
            "running_since": runtime["running_since"],
            "paused_since": runtime["paused_since"],
            "session_since": runtime.get("session_since"),

            "current_uptime_seconds": self.elapsed(
                runtime.get("session_since"),
                observed,
            ),

            "current_running_seconds": self.elapsed(
                runtime["running_since"],
                observed,
            ),

            "running_seconds": round(running, 3),
            "paused_seconds": round(paused, 3),

            "compute_reserved_seconds": round(
                running + paused,
                3,
            ),

            "uncertain_seconds": round(
                runtime["uncertain_seconds"],
                3,
            ),

            "last_observed_at": observed,

            "simulated": False,
        }
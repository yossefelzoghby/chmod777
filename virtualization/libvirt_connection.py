import os
from typing import Protocol

from .validators import VMError


class HypervisorAdapter(Protocol):

    def create(self, domain_xml: str) -> str:
        ...

    def transition(self, state: str, action: str) -> str:
        ...


class MockLibvirtConnection:

    mode = "mock"

    TRANSITIONS = {
        "start": {
            "stopped": "running",
        },
        "shutdown": {
            "running": "stopped",
        },
        "force_stop": {
            "running": "stopped",
            "paused": "stopped",
        },
        "pause": {
            "running": "paused",
        },
        "resume": {
            "paused": "running",
        },
        "restart": {
            "running": "running",
        },
        "delete": {
            "stopped": "deleted",
        },
    }

    def __init__(self):
        environment = os.getenv("APP_ENV", "development").lower()

        if environment not in {"development", "test", "local"}:
            raise VMError(
                "MOCK_DISABLED",
                "Mock hypervisor is forbidden in this environment.",
            )

    def connect(self):
        return {
            "connected": True,
            "mode": "mock",
            "real_hypervisor": False,
        }

    def create(self, domain_xml):
        if not isinstance(domain_xml, str) or not domain_xml:
            raise VMError("INVALID_DOMAIN", "Missing domain XML.")

        return "stopped"

    def transition(self, state, action):
        next_state = self.TRANSITIONS.get(action, {}).get(state)

        if next_state is None:
            raise VMError(
                "INVALID_STATE",
                f"Action {action} is not allowed in state {state}.",
            )

        return next_state


def connect_libvirt(mode="mock"):
    if mode != "mock":
        raise VMError(
            "REAL_ENGINE_UNAVAILABLE",
            "Real Libvirt execution requires final host integration.",
        )

    return MockLibvirtConnection()
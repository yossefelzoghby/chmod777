"""Deterministic subprocess doubles for the per-VM network helper lifecycle."""
from pathlib import Path

HELPER = "/usr/local/sbin/chmod777-guest-network"


class FakeProcess:
    def __init__(self, *, returncode=None, stdout=b"", stderr=b""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr
        self.pid = 99999999

    async def communicate(self):
        return self.stdout, self.stderr

    async def wait(self):
        if self.returncode is None:
            self.returncode = 0
        return self.returncode

    def terminate(self):
        self.returncode = 0

    def kill(self):
        self.returncode = -9


def _guest_address(network_id):
    n = (int(network_id, 16) % 16384) * 4
    return f"10.252.{n // 256}.{n % 256 + 2}"


async def fake_network_subprocess_exec(*args, **kwargs):
    """Mock setup, QEMU entry and cleanup without root or real namespaces."""
    if len(args) >= 4 and args[0] == "sudo" and args[1] == "-n" and args[2] == HELPER:
        action = args[3]
        network_id = args[4]
        if action == "setup":
            return FakeProcess(returncode=0, stdout=(_guest_address(network_id) + "\n").encode())
        if action == "enter":
            qemu_args = args[5:]
            try:
                pid_index = qemu_args.index("-pidfile")
                pidfile = Path(qemu_args[pid_index + 1])
            except (ValueError, IndexError):
                raise AssertionError("QEMU command is missing its PID file")
            pidfile.write_text("99999999\n", encoding="ascii")
            return FakeProcess(returncode=None)
        if action == "cleanup":
            return FakeProcess(returncode=0)
    raise AssertionError(f"Unexpected subprocess command in test: {args!r}")

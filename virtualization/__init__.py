"""chmod777 virtualization engine."""

from .vm_manager import VMManager

from .validators import (
    TrustedContext,
    VMError,
)


def create_real_manager(**kwargs):

    from .real_vm_manager import (
        RealVMManager,
    )

    return RealVMManager(**kwargs)


__all__ = [
    "VMManager",
    "TrustedContext",
    "VMError",
    "create_real_manager",
]
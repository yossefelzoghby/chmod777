"""Rootless Podman container management for chmod777 (Member 4).

The package is deliberately layered so the security-relevant decisions are in one
place each:

* :mod:`podman_runtime` - the only module that starts a process; typed,
  allowlisted, ``shell=False``, rootless-verified, bounded.
* :mod:`identity_manager` - one Linux runtime identity per tenant.
* :mod:`workspace_manager` - per-owner files, path and archive safety.
* :mod:`dockerfile_manager` - Dockerfile/Containerfile CRUD.
* :mod:`image_manager`, :mod:`registry_manager` - images and Docker Hub.
* :mod:`security_policy` - deny-by-default evaluation and hardening flags.
* :mod:`container_manager` - lifecycle, quotas, admission, ownership checks.
* :mod:`container_monitor`, :mod:`runtime_tracker` - usage events and accounting.
* :mod:`image_scanner` - Trivy findings with a deny policy and audited exceptions.
* :mod:`network_adapter` - per-tenant networks and the port-publishing gateway.

No Docker daemon, Docker socket, Docker SDK, ``podman-remote`` or
``podman system service`` is used anywhere in this package.
"""

__all__ = [
    "podman_runtime",
    "runtime_interface",
    "identity_manager",
    "workspace_manager",
    "dockerfile_manager",
    "image_manager",
    "registry_manager",
    "container_manager",
    "container_monitor",
    "runtime_tracker",
    "security_policy",
    "image_scanner",
    "network_adapter",
]

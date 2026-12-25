# Task 3 — Batch 1: network infrastructure (mock development)

Python 3.13, standard library only. No privileges, dependencies, or host changes. Run from repository root:

```powershell
py -3.13 -m unittest discover -s networking/tests -v
```

## Integration

`NetworkManager("storage/networking.db", mode="mock")` implements persistent per-owner network allocation with one /24 per tenant, ownership checks, idempotent creation/attachment, globally unique MAC inventory, guarded release/deletion, XML preview, null unavailable metrics, and integrity reconciliation. Default pool 10.240.0.0/16 is a **development fixture**, not an approved production subnet. Configure exclusions before first allocation; settings cannot silently change on restart. All timestamps are UTC ISO-8601. The owner/VM identifiers are UUID strings. The backend must supply a fresh trusted context and obtain VM ownership and MAC from trusted VM inventory. The methods are internal, not HTTP endpoints. For Task 1's fixture, map returned network_id to owner_id; later replace the fixture with `validate_network_assignment` using trusted inventory. `host.metrics` is required for host metrics. No administrator bypass for ownership is implemented.

The firewall model is a unit-testable decision model for new IPv4 guest-originated flows, not a packet filter. Libvirt XML is only a preview and MUST NOT be activated as proof of isolation. Production mode refuses to start. Mock data must not be used for real console authorization or billing. SQLite is standalone persistence, not the production PostgreSQL integration.

## Pending real host work

Coordinate the actual host, LAN/DHCP ranges, VPN routes, existing Libvirt networks, Podman egress/published ports, and admin access before selecting the real pool. Task 1's real hypervisor adapter is pending. Implement a separately privileged allowlisted network worker and verify kernel enforcement before attaching or starting any guest. Install persistent default-deny host/forward/bridge rules, IPv4 and IPv6 policy, DHCP/DNS exceptions, source MAC/IP checks including DHCP bootstrap, and explicit egress. Cover established return traffic without permitting new cross-tenant traffic. Prevent raw VNC access. Reconcile host state, leases, counters, and drift; fail closed on policy failure. See firewall_rules/DEPLOYMENT.md. Static LAN address and two-device reboot tests are pending on dedicated host. Batch 2 covers console/session modules and proxy.

Independent review follow-up: see `REVIEW_RESPONSE.md` for corrected validation, policy manifest, HTTP/CSRF and session changes and the remaining acceptance gates. Real mode remains guarded.

Production adapter and fail-closed recovery candidate: see `PRODUCTION_CANDIDATE.md`. This is not a production activation instruction; the real-mode guard remains intact.

Updated-review patch: see `RECONCILIATION_RUNBOOK.md` for periodic reconciliation, emergency recovery on inventory failure, supervised deployment and controlled reservation changes. Production safety guards remain enabled; real Linux and browser connectivity evidence is pending.

# Independent review response — follow-up to b3cb2af

Status: candidate code fixes, not production acceptance. Preserve mock mode, all existing tests and the real-mode guard. No Linux firewall, guest, browser GUI, host LAN or Podman changes were executed by this patch. Vite/package-lock from b3cb2af must be preserved.

| Review section | This patch / remaining evidence |
|---|---|
| 1 | Worker candidate checks exact plans, admission and leases. Production NetworkManager lifecycle adapter, reservations/database and trusted worker integration remain open; real-mode guard stays. |
| 2 | Host operator procedure below. LAN values, two clients and reboot evidence outstanding. |
| 3 | Existing nft renderer retained; persistent manifest is not persistent packet enforcement. Reviewed boot ordering, live L2/IP/ARP/IPv6/egress/published port validation outstanding. |
| 4 | Reject multiple NICs, hostdev, wrong NIC type/source/MAC/filter/IP/port isolation; mock XML regression tests. Requires verification against actual live and persistent domain XML. |
| 5 | Root-private manifest, atomic replacement, exact plan membership and current digest checks. Failed apply invalidates approval. Requires live privilege/filesystem, filter inventory and nft checks; serialize all operations in trusted worker. |
| 6 | Reconcile reports admission; explicit reconcile_and_hold persists blocked manifest and lists affected VM IDs. No autonomous monitor or automatic packet quarantine; running VMs must be isolated promptly by operator. Lifecycle worker must honor gate before every start. |
| 7–8 | Existing SSH/VNC adapters retained; explicit SSH host-key rejection label. Actual transport and browser/VM evidence outstanding. |
| 9 | Authenticated safe HTTP without Origin allowed; present foreign Origin denied; strict Origin for WS/mutations; real mode requires injected CSRF validator. Browser POST sends X-CSRF-Token from trusted server-rendered meta element. Actual backend CSRF contract and HTML bootstrap outstanding. |
| 10 | Default 3; bounded owner-scoped list pagination; local elapsed display; explicit simulated flag for new events. Production database, quota coordination, server-authoritative browser duration, full event envelope/state-before and durable backend consumer outstanding. |
| 11 | Safe SQLite deny audit for ticket scope/owner/replay/expiry, request and WS authorization, termination errors; successful issuance/redemption and closure retained as session events. Full production audit sink, firewall audit and precise transport failure coverage outstanding. |
| 12 | Candidate matching lease checks current expiry, MAC, reserved IP and prefix; never claims guest liveness. Real lease parsing and metrics/access-control integration outstanding. |
| 13–14 | No change to trusted-lab-only Podman restriction. Nginx template and TLS deployment pending host integration. |
| 15 | Browser CSRF and timer source changes and protocol tests; npm ci/build on Windows and GUI evidence outstanding. |
| 16–17 | Packet tests and real recovery tests outstanding. Mock regression tests are not live proof. |
| 18–19 | Team contracts, final production integration, real screenshots and measurements outstanding. Keep PR in feature/network-security; do not self-merge. |

## Deployment sequence and safety boundary

1. The designated host operator runs `bash networking/scripts/host_preflight.sh` on authorized Ubuntu, not Windows. Record interface, gateway, DNS, DHCP range, current leases, routes, existing firewall and listeners; do not publish secrets or unrelated infrastructure details. Reserve a free address with the network administrator, check DHCP allocations and address conflict detection; prefer router DHCP reservation. For approved Netplan changes retain local console access, back up configuration, use `netplan generate` and `netplan try` with rollback, verify gateway, DNS and internet before confirming. Test restricted management SSH and only HTTPS access from two client devices; repeat after planned reboot. Never use example LAN IP as actual assignment.
2. Deploy reviewed root-owned code and manifest directory outside writable repository. `/var/lib/chmod777-network` must be root-owned 0700, policy file root-owned 0600. The gateway never accesses root worker or raw sockets. Use a single trusted serialized lifecycle/allocator worker and production inventory; stage policy updates with guests stopped. `apply_policy` syntax-checks candidate rules, invalidates old manifest before mutation and saves new exact inventory after reading live digest. Manifest is approval, not proof of filtering. Validate Libvirt `clean-traffic` definition and actual per-interface filter before boot; verify both active and persistent XML (current method reads default domain XML). Do not bypass guard, allow same-tenant mode, or enable VM/network autostart before acceptance. Use reviewed root-owned nft include + boot service ordering with existing distribution firewall; don't flush global rules. Boot activation must revalidate policy and inventory and block VM start if unavailable; implementation and service tests still required.
3. On drift or inventory failure, invoke `reconcile_and_hold` through the trusted worker under the lifecycle lock, deny new starts and use approved operator action to suspend or isolate affected guest networks. Do not delete guest data. Verify actual packet cessation. Resolve discrepancy and reapply reviewed policy only after operator approval. Current code does not auto-suspend guests or install boot units. An unexpected network outside the project namespace is not safe to alter automatically.
4. Provision two test guests with verified SSH host keys, unique fixed reservations and protected loopback VNC. Ensure raw VNC, database, Libvirt and management endpoints cannot be reached from clients/tenant guests. Member 4 restricts untrusted containers until a proven boundary exists. Member 5 supplies real auth callback, CSRF validator bound to authenticated session, authoritative quota, server session ledger and event consumer. Never share demo bearer, private keys, tokens or console contents. Use separate real/mock DBs. Serve browser HTML from same-origin authenticated backend with `<meta name="csrf-token" content="...">` generated safely for the current session (no static token); configure no-store response and accepted Origin. Header name must agree with backend. Do not expose local echo demo. Keep Nginx internal listener loopback, trust forwarded headers only from proxy, run `nginx -t` before reload. TLS must be trusted by two clients.
5. Execute `npm ci`, `npm test`, `npm run build`; verify actual browser display, denied connection, timer, full screen, disconnect and fresh ticket reconnect. UI timer uses local monotonic elapsed time for display only, not billing or authoritative reporting. Capture actual guest screenshots with no secrets. Real acceptance includes packet tests both directions, DNS/DHCP/NAT, spoofing, IPv6, unauthorized NICs, raw VNC denial, published-port bypass, host restart, firewall drift, live session deactivation, gateway restart, Libvirt/network interruption. Record expected/actual and evidence for every check; do not report simulated transport as real.

## Test evidence template

| Area | Expected | Actual | Evidence |
|---|---|---|---|
| A→B and B→A | Blocked | NOT RUN | — |
| Management, raw VNC, published ports | Blocked | NOT RUN | — |
| DHCP/DNS and approved NAT | Allowed | NOT RUN | — |
| Unauthorized egress, spoof, IPv6 | Blocked | NOT RUN | — |
| Additional NIC and policy drift | Denied / existing guests isolated | Mock regression only | automated logs |
| SSH / changed host key / resize | Real interactive / mismatch denied | NOT RUN | — |
| VNC boot / keyboard / mouse / reconnect | Real display with fresh ticket | NOT RUN | — |
| Host restart and two clients | Stable HTTPS / WSS | NOT RUN | — |
| Deactivation/restart/timeout | Actual closure and duration | Mock tests only | automated logs |
| Production storage and security events | Durable, nonbilling, authorized | NOT RUN | — |

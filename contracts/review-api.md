# Review API and integration contract (proposed v1)

All routes `/api/v1`. Authenticated secure cookie, CSRF on mutation, strict Origin, owner derived server-side. Success envelope `{"data": ..., "request_id": "uuid"}`; error envelope `{"error":{"code":"...","message":"Request rejected"},"request_id":"uuid"}`. HTTP 404 for inaccessible/missing resource alike; HTTP 403 for forbidden methods or permissions, 409 for quota/state/ticket conflicts, 422 for schema/catalog validation. Creation/actions return 202 + `{id,job_id,resource_id,operation,state,error,created_at,finished_at}`. Inspect job status and events. All mock responses are explicitly marked where provider-dependent.

## New / changed routes

| Route | Input / response data |
|---|---|
| GET /os/templates, /os/templates/{id} | list / item: `{id,name,family,version,min_vcpu,min_ram_mib,min_disk_gib,boot_mode,tpm_required,access_methods,mock,available}` |
| PATCH /admin/os/templates/{id} | `enabled,reason,password,otp`; returns catalog item. Reauthenticated `resource.manage_all`. |
| POST /vms, /vms/import | `VMCreate` JSON schema; identical validation and idempotent job. Import file raw JSON bytes (not host path or arbitrary archive). |
| PATCH /vms/{id} | `VMUpdate`: optional name, vcpu, ram_mib, disk_gib; stopped/no pending operation; same validated resource response `{id,owner_id,name,kind,state,config,created_at,mock}`; no disk shrink. |
| POST /vms/{id}/disk/expand | `{disk_gib: integer}`; absolute new size, same rules as PATCH. |
| POST /vms/{id}/ssh/session, /vnc/session, /containers/{id}/terminal/session | `{id,ticket,expires_at,mock,gateway_available:false}`; ticket raw only at issue; expiry 60 seconds. |
| POST /sessions/{id}/mock-consume | `{ticket}`; same issuing authenticated session; one use only; `{id,resource_id,method,expires_at,revoked_at,consumed_at,started_at,last_activity,ended_at,duration_seconds,disconnect_reason,mock}`. |
| POST /sessions/{id}/mock-heartbeat | no body; same issuing session, live resource, 120s idle window; same lifecycle response. |
| GET /sessions; DELETE /sessions/{id} | list or close; close also returns `revoked:true`. Server timestamps, duration ends at last activity + idle bound, not billed dashboard time. |
| GET /images/search?q=; GET /images | local authorized inventory only; search returns `{mock,results:[resource...]}`, list returns array. Registry `/registry/search` returns mock reference strings, not local resources. |
| POST/DELETE /images/{id}/share/{user_id} | owner-only grant/revoke; `{shared:bool}`; prevent unshare/delete while referenced by a container. |
| GET /images/{id}/scan | authorized image; `{mock:true,status:"not_scanned",findings:[],verdict:"unknown"}`; no claim of clean image. |
| POST /dockerfiles; PATCH /dockerfiles/{id} | `name,content,format` (`Dockerfile` or `Containerfile`). Build uses immutable snapshot, not host path. |
| POST /networks; GET /networks | `name`; returns mock isolated tenant network ID or scoped list. Actual subnet allocation external. |
| POST /containers | `ContainerCreate` schema. Commands argv only; environment values non-secret; port mapping requests are container_port, protocol, optional requested_host_port 1024–65535; provider must allocate loopback/private mapping, no client-chosen host address. Volumes managed by platform; only allowed guest mount targets `/data`, `/app/data`, `/mnt/data` and subdirs. No host bind mounts, privileged mode, runtime sockets or host network. |
| GET /vms/{id}/metrics; /containers/{id}/metrics | `{id,mock,state,cpu_percent,ram_used_mib,disk_allocated_gib,network_rx_bytes,network_tx_bytes}`. Synthetic values. |
| GET /billing/wallet, /pricing, /transactions, /usage, /summary | mock balance mCT, pricing list, credits, serialized usage events, zero recorded debits / `metering_available:false`; no actual charge. |
| POST /billing/estimate | `{resource_type:"vm"|"container"|"image",hours:1..720}` -> `{mock,estimated_milli,unit,hours}`. Fixture only. |
| GET /admin/users/{id}/billing | `{wallet,summary,transactions,usage}` scoped to selected target; `billing.adjust`. |
| POST /admin/users/{id}/credits | `amount_milli,reason,password,otp`, Idempotency-Key required; response wallet + `replayed`; same key with different target/amount/reason conflicts. |
| PATCH /admin/pricing/{resource_type} | `rate_milli,reason,password,otp`; response `{mock,resource_type,rate_milli}`. |
| GET /admin/billing, /admin/infrastructure, /admin/users/{id}/cleanup-status | mock pricing and scoped transaction link, mock host capacity + allocated, system cleanup jobs and remaining allocated storage; no physical cleanup claim. |

## Provider boundaries and integration

`backend/services/providers.py` defines protocols: virtualization `apply(session, resource, operation)->Result(state,engine_ref)`, `configure(session,resource,config)->Result`, `metrics(resource)->dict`; provisioning `validate_template(template)->bool`; Podman extends compute with `image_size_gib(config)`, `scan(resource)`, `metrics`; network `describe(session,resource)`; remote `authorize(resource,method)`; host `capacity()->{vms,containers,vcpu,ram_mib,disk_gib,remote_sessions}`; billing `authorize/view/estimate/credit/pricing`. The mock shares the database transaction, so rollbacks also undo simulated external effects; real adapters cannot assume this.

Worker reads trusted job ID, owner, resource, operation and validated config from private durable DB, locks owner before resource and quota capacity, revalidates status, ownership, job type, resource state, template, authorized image/network, balance and capacity. Do not pass browser-supplied principal, host path or target to execution. Actual worker transport must authenticate its principal (private Unix socket peer credentials or mutually authenticated private channel), allow only typed operations, deny generic commands, verify the per-job authorized identity, return safe stable error code, and use a durable lease/operation ID with idempotent provider reconciliation. Current mock worker runs as DB principal only; production guard remains. Real `configure` must be queued as typed worker operation, not executed inside public API.

States: create/pull/build creating→stopped; start/resume→running; pause→paused; stop/shutdown/force-stop→stopped; delete only stopped/failed/creating→deleted. Job states pending/running/succeeded/failed/cancelled; failure does not imply deletion or successful stop. External side effects require verified completion and cleanup. Mock snapshots contain no engine credentials.

Member 2 must confirm actual 13 catalog identifiers, versions, min resources, guest-auth provisioning and boot/TPM requirements. Member 3 must bind ticket to trusted resolved engine endpoint, verify owner/session, consume atomically, enforce expiration/heartbeat/revocation, record server time, and never reveal host listeners. Member 4 must agree registry/image measurement and rootless volume/port/network authorization; do not mount arbitrary host paths or use Docker daemon. Member 4 billing engine owns financial records and deductions; synthetic mock tables must not be migrated as real money/ledger. `events/delivery.py` exposes durable pending event query and idempotent acknowledgement; consumer must commit `event_id` deduplication + ledger/cursor atomically *before* ACK. Duplicate delivery after crash is expected; no public ACK route. Actual private consumer DB role/transport and event schema changes require contract review. `PasswordResetDelivery` requires trusted verified destination lookup and protected delivery (no tokens in logs/public response); test sink uses a synthetic username, real verified channel not configured.

## Completion contract additions

- `POST /api/v1/vms/{rid}/configure` (202): same validated CPU/RAM/disk fields as VMUpdate, optionally with name, requires an idempotency key. Returns existing job envelope. `GET /jobs/{id}` reports success/failure/cancellation; reserved capacity counts until completion. PATCH hardware changes and disk-expand use the identical 202 queued workflow and idempotency requirement; name-only PATCH returns 200. The worker alone emits confirmed usage events.
- `GET /api/v1/admin/billing?offset=0&limit=25`: billing.adjust; pricing + paginated transactions across tenants. Each record includes owner_id, signed amount_milli, kind, created_at and id. `PATCH /api/v1/admin/pricing` accepts resource_type, rate_milli, password, otp, reason; existing per-resource path remains. Admin per-user billing includes wallet, usage, transactions, summary; synthetic debit fixture amounts are explicit inputs to trusted tests, never metered by backend.
- `GET /api/v1/admin/users/{id}/cleanup-status`: mock status (pending, in_progress, requires_attention, complete), jobs, remaining_resources, allocation. Files/history retained, physical cleanup unavailable.
- Registry, tags and logs call provider methods; explicit requested host ports are reserved across all non-released containers. No socket exposure, no privileged operations.
- Reset delivery adapter resolves a previously verified destination by immutable user ID, sends token privately, and failed delivery invalidates the token. Test sink only by default; no verified external delivery configured.
- For each new successful resource operation, the usage-event reconciliation object includes source_sequence (positive per-resource counter) and legacy_order_unknown (true only for historical unsequenced events). Configure is a supported event type. Consumer must ACK after durable dedup/ledger commit; retry does not send subsequent events for that resource after a failed ACK. Transport/principal and financial ledger integration remain team gates.

## Final independent additions
See [final-independent-handoff.md](final-independent-handoff.md) for verified account/email/MFA, protected container environment and versioned non-billable allocation quote request/response examples.


## Independent closeout (0006)
- History endpoints: offset (>=0, default 0), limit (1..100, default 25), newest-first time then ID; pagination metadata at top level except nested admin billing histories. Data shape retained. Stable IDs permit dedup across pages; offset pagination is not a snapshot during inserts.
- Admin health GET /admin/health (security.read): mock, database, worker, worker_last_seen (epoch seconds or null), heartbeat_timeout_seconds. Authentication still requires DB availability.
- POST /admin/users/{user_id}/anonymize: AdminAction password, OTP, reason, confirm. Only non-admin account deleted >=30 days. 200 includes user_id, anonymized_at, replayed, history_preserved; 409 retention or protected target. No physical storage deletion.
- All success responses have explicit OpenAPI models, including 200 rename and 202 queued hardware PATCH. No container secret material in public resource models. Local SMTP delivers only synthetic example-domain messages.

# API integration — proposed v1

All browser requests go to the same origin `/api/v1`. `src/services/api.ts` is the single typed client and `src/types/index.ts` contains the data shapes. These endpoint names and payloads are a **proposal**, not a claim that the backend team already implemented them. Agree on a shared contract with Members 3–5 before enabling real mode. Do not move host/guest network addresses or privileged sockets into the frontend.

## Authentication
- `POST /auth/login` {username,password}; response `{account:{user,csrf_token,expires_at}}` or `{mfa_required:true,challenge_id}`.
- `POST /auth/mfa` {challenge_id,code}; response account; `GET /auth/session`, `POST /auth/logout`, `POST /auth/heartbeat`, `POST /auth/register`, `POST /auth/reset`, `PATCH /auth/profile`, `POST /auth/password`, `POST /auth/mfa/enroll`.
- Real backend issues a Secure, HttpOnly, SameSite session cookie and validates CSRF on authenticated mutations. Frontend keeps only current CSRF value in memory. Login, MFA, invitation and reset require the backend's pre-authentication CSRF/origin and rate-limit policy. Never accept role or owner from browser. Reset and invitation delivery, MFA setup and reauthentication must be integrated with the identity service.
- The UI clears query cache and unmounts console clients on sign out/account change, checks server expiration, and sends heartbeat. Server owns revocation and actual session lifetime. WebSocket revocation must be implemented at the gateway, not just in the UI. Logout failures explicitly say server logout was not confirmed.

## Resource endpoints
| Method | Path | Input / response |
|---|---|---|
| GET | `/overview`, `/os-catalog`, `/networks`, `/metrics` | Typed overview, catalog, approved networks, scoped metrics |
| GET/POST | `/vms`, `/containers` | Owned list or typed VMConfig/ContainerConfig -> 202 job_id |
| GET | `/vms/{id}`, `/containers/{id}` | Owned resource details |
| POST | `/vms/{id}/actions/{action}`, `/containers/{id}/actions/{action}` | State transition or edit/delete payload -> 202 job_id |
| GET | `/vms/{id}/metrics`, `/containers/{id}/metrics`, `/containers/{id}/logs` | Scoped metrics, bounded text logs |
| GET | `/jobs` | Owned job list; status pending/running/succeeded/failed/cancelled |
| GET | `/sessions` | Own session list, durations and state |
| POST | `/vms/{id}/console`, `/containers/{id}/console` | `{kind}` -> short-lived ConsoleTicket |
| POST | `/sessions/{id}/terminate` | Revoke owned session |
| GET/POST | `/dockerfiles` | File list or create/update `{file_id?,path,content}` |
| DELETE | `/dockerfiles/{id}` | Delete authorized file |
| GET/DELETE | `/images`, `/images/{id}` | List or 202 image deletion job |
| POST | `/images/build`, `/images/pull` | `{file_id,name,tag}` or `{name,tag}` -> job |
| GET | `/registry/search?q=` | Registry results through backend |
| GET | `/pricing`, `/wallet`, `/usage`, `/activity` | Scoped pricing, ledger, usage and activity |
| POST | `/pricing/estimate` | `{kind,cpu,ram_mib,disk_gib}` -> Estimate |

VM example (synthetic):
```json
{"name":"lab-vm","os_id":"ubuntu","vcpu":4,"ram_mib":8192,"disk_gib":80,"hostname":"lab-vm","guest_username":"clouduser","network":"private-default","connection":"both","ssh_public_key":"ssh-ed25519 AAAA... public-key-placeholder"}
```
The example is illustrative; a real key must be validated by the backend. Never put guest credentials in logs, review pages, JSON config exports or URLs. Actual allocation, template availability, quota and pricing are backend decisions. Container environment secrets are request fields only; do not return them in list/detail payloads.

## Admin endpoints
`GET /admin/overview`, `/admin/users`, `/admin/users/{id}`, `/admin/resources`, `/admin/audit`, `/admin/jobs`, `/admin/maintenance`; `POST /admin/users` invitation; `POST /admin/users/{id}/actions/{action}` with reason and action-specific fields; `POST /admin/pricing`, `/admin/maintenance` with reason. Quota uses `{quota:{cpu,ram_mib,disk_gib,resources}}`. Credit adjustment uses `{amount,reason}`; delete `{confirm,reason}`. Require server-side authorization, audit and reauthentication where appropriate. Destructive cleanup and last-admin protection remain server-owned. No tenant console access in the admin UI.

## Console gateway contract
- Authorization response: `{session_id,endpoint,expires_at,ticket?}`. Real `endpoint` is a relative path under `/api/v1/console/`; no arbitrary URLs, query token, credentials, or host addresses. Production HTTPS/WSS only. Same-origin gateway authenticates the session and resource on every new connection.
- SSH/terminal transport: client sends JSON `{type:"authorize",ticket}` if ticket present, then `{type:"resize",cols,rows}` and `{type:"input",data}`. Gateway replies with raw terminal text or binary UTF-8 chunks; explicit handshake protocol, revocation, error frames and rate limits must be agreed. Browser never runs host shell. xterm is only the client; real gateway supplies PTY I/O.
- VNC: noVNC RFB over authorized same-origin WSS. Gateway must issue/validate its short-lived HttpOnly authorization cookie and bridge to the approved VM's private VNC endpoint. No public raw VNC port. Real ticket authorization, VNC auth, reconnect and server-driven revocation must be tested.
- Local fixture `/__fixture/ssh`, `/__fixture/terminal`, `/__fixture/vnc` is loopback-only and reachable only through Vite's development proxy. It uses synthetic protocol output and a generated RFB framebuffer; it is not a guest OS or a real SSH server. It does not run any command. Never expose it on a shared network or deploy it.

## Response conventions
Success `{data: ..., request_id: "uuid"}`; async creation HTTP 202 `{data:{job_id:"uuid"},request_id:"uuid"}`. Error `{error:{code,message},request_id}`. Provide safe messages only; do not reveal tenant existence via 403/404 differences or error contents. Frontend does not retry unsafe job submissions. For integration, add server idempotency keys and cursor pagination contract; this mock uses client-side pagination on small synthetic lists.

## Production configuration
Build with `npm run build`; reverse proxy serves `dist/` and `/api/v1` on HTTPS, forwarding authorized WebSocket upgrades. Configure CSP and security headers at reverse proxy; Monaco workers and chart styles require testing under the final CSP. Vite `dev:api` proxies to `API_PROXY_TARGET` for local development only. Production mocks are disabled with `import.meta.env.DEV`; `mockServiceWorker.js` is generated for development and ignored in Git; remove it from production build (the build script does this). Do not publish the local fixture server. No browser registry credentials, Docker daemon, Docker socket, rootful Podman, Libvirt socket or PostgreSQL credentials.

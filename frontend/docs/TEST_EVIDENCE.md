# Task 6 verification evidence

Environment: Node 22.16.0, system TypeScript compiler, Python 3.13, websockets 16.0, Pillow 12.3.0. Tested synthetic inputs only. No physical cloud server or real backend was provided.

| Test | Expected | Actual | Result |
|---|---|---|---|
| Core TypeScript strict compilation | No type errors in types, validation, fixtures and mock engine | Compiled successfully by `scripts/test-core.cjs` | PASS |
| TypeScript / TSX parser | Zero syntax diagnostics | 26 source/test files parsed, zero syntax errors | PASS |
| Core mock API and validation | All assertions succeed | 55 checks passed (log below) | PASS |
| Local terminal WebSocket | Connection and echo without shell execution | Synthetic `echo hello` returned expected text | PASS |
| RFB 3.8 local VNC fixture | Successful negotiation and 640×360 raw framebuffer | Binary handshake and framebuffer length verified | PASS |
| Local fixture origin guard | Unknown Origin refused | WebSocket handshake rejected | PASS |
| npm dependency resolution | Lockfile and installed package versions | Registry DNS resolution failed (EAI_AGAIN); lockfile not generated | BLOCKED |
| Full type check and production build | All React/Vite dependencies resolved and build succeeds | `TS2688: Cannot find type definition file for 'vite/client'` (dependencies unavailable) | BLOCKED |
| Dependency audit / Vitest / Playwright | Installed dependencies and passing tests | Test source supplied; could not execute browser/component stack | NOT RUN |
| Actual UI screenshots | Browser screenshot evidence | Capture script supplied; screenshots not generated | NOT RUN |
| Real API, actual QEMU/Podman workload, gateway, billing and physical server tests | Authenticated integrated cloud works and negative security tests pass | No real integration services in supplied repository | NOT RUN |

The offline test results validate the simulated logic, not real server security or browser compatibility. No performance measurements from an unexecuted build are claimed. Run the remaining commands in README.md and record new results before review/merge.

## Actual core test output

```text
PASS 13 OS choices; no duplicate IDs
PASS Pricing example: 20 CT/h, 60 CT/3h, 940 balance
PASS Container rate and partial hour
PASS Valid VM configuration
PASS Invalid numeric and hostname values rejected
PASS Unavailable template rejected
PASS Private key cannot be submitted as public key
PASS JSON upload rejects secrets and paths
PASS Sanitized JSON config accepted
PASS CSV formula injection mitigated
PASS Console endpoint allowlist, no URL tokens
PASS Anonymous API returns 401
PASS Generic invalid credential response
PASS Alice sees her seeded VMs
PASS Normal user denied admin API
PASS Missing CSRF denied
PASS Unapproved network rejected
PASS Excess quota rejected
PASS Creation returns 202 job, not success
PASS Job pending before completion
PASS Job completes asynchronously
PASS Created resource is stopped; secret omitted
PASS Duplicate names rejected
PASS Running VM receives local console fixture ticket
PASS Power action revokes active console
PASS Delete requires explicit confirmation
PASS Valid container input and invalid host volume
PASS Dockerfile path traversal rejected
PASS Dockerfile save returns authorized ID
PASS Build submitted as async job
PASS Registry pull submitted as async job
PASS Local image container flow accepted
PASS Registry container flow accepted
PASS Custom build container flow accepted
PASS Three container flows complete; env secret not exposed
PASS Pulled and built images appear in catalog with scan status
PASS Denied build policy cannot be bypassed via wizard
PASS Dashboard and remote sessions are non-billable
PASS Tenant B cannot see tenant A resource ID
PASS Bob list isolated from Alice
PASS Insufficient balance rejected
PASS Bob has separate low-credit wallet
PASS Admin MFA grants authorized user list
PASS Last admin protected
PASS Admin adjustment updates Bob ledger only
PASS Account deactivation confirmed by job
PASS Reactivation restores account only
PASS Injected 403 response
PASS Injected 404 response
PASS Injected 409 response
PASS Injected 422 response
PASS Injected 429 response
PASS Injected 503 response
PASS Injected session expiry returns 401
PASS Expired account cannot access admin

55 checks passed. Core mock API only; does not prove real backend security or browser integration.

```

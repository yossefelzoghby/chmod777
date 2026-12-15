# Suggested draft pull request

Title: Task 6 — User portal, admin dashboard and mock cloud API

## Summary
- Implemented separate user/admin portals with resource management, 13 OS catalog, VM creation, container workspace, monitoring, virtual credit billing, and administration.
- Added typed API layer, MSW synthetic data, asynchronous jobs, isolated test accounts, local console protocol fixture, design and integration documentation.
- Added core, component and Playwright tests and user-manual screenshot capture script.

## Verified
- Core mock-server and validation checks passed in authoring environment (see `docs/TEST_EVIDENCE.md`).
- TypeScript/TSX source syntax check passed; core mock TypeScript compiled in strict mode.
- Local terminal WebSocket and RFB protocol checks passed, including origin rejection.

## Before merging
- Install dependencies and commit `package-lock.json`; run production build, full tests, dependency audit and screenshot capture; record actual results.
- Agree API contracts with backend, provisioning, networking and billing teams; test real auth/CSRF/tenant isolation and console gateways, real workloads and billing on physical server.
- Review remaining limitations in `docs/PROJECT_REPORT.md`; obtain instructor approval for Podman substitution as required.

Scope: `frontend/` only. Base: `development`; compare: `feature/frontend`. Draft pending integration and verification. Request team review; no self-merge.

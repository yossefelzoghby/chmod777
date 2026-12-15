# chmod777 — Task 6: User Portal & Admin Dashboard

**Member 6 | `feature/frontend` | scope: `frontend/` only**

A standalone private-cloud frontend implementation with synthetic MSW API, plus typed integration adapters. Real infrastructure, billing and authorization must be supplied by the other modules. This is a substantial mock implementation submitted for development review, not a production-ready or physically integrated release.

## 1. Prerequisites
- Node.js 22 LTS (or supported 20.19+); npm; Git; Chrome/Chromium.
- Internet access for npm packages and Playwright browser download.
- Optional Python 3.10+ for the loopback console fixture.

From repository root:

```bash
cd frontend
npm install
npm run dev
```

Open **http://127.0.0.1:5173**. `predev` generates MSW's worker with the installed version. The dev server binds only to loopback. No physical host is needed for synthetic API workflows.

| Demo username | Password (public fixture only) | Role |
|---|---|---|
| alice | DemoCloud!2026 | User, seeded resources and 940 CT |
| bob | DemoCloud!2026 | Isolated user, 12 CT low-balance example |
| admin | DemoCloud!2026 | Administrator, MFA code `123456` |

Click any demo account on the login screen, then Sign in. Mock records and session state are memory-only; a full reload resets them. Production does not start MSW or show demo accounts. Do not use these credentials for a real account.

## 2. Local console fixture (optional)

Open a second terminal in `frontend/`:

```bash
python -m venv .venv
# Windows: .venv\Scripts\python -m pip install -r scripts/requirements-fixture.txt
# Windows: .venv\Scripts\python scripts/console_fixture.py
# Linux/macOS:
.venv/bin/python -m pip install -r scripts/requirements-fixture.txt
.venv/bin/python scripts/console_fixture.py
```

The fixture binds `127.0.0.1:8765`; Vite proxies `/__fixture/*` on the same development origin. In Alice's running VM select SSH or VNC. The terminal supports synthetic echo/help/clear output only and does not execute commands. The RFB fixture returns an actual protocol framebuffer with clearly synthetic content. It is **not** a real VM, SSH server or host shell. Never expose the fixture to a shared network.

## 3. Verification and lockfile

```bash
npm run test:core
npm run test:syntax
npm test
npm run build
npx playwright install chromium
npm run test:e2e
npm run screenshots
npm audit
```

The source archive pins direct dependency versions in `package.json`. npm registry access was unavailable in the authoring environment, so an actual resolved `package-lock.json` is **not included**. `npm install` creates it; verify it is present and commit it with your frontend source. Then other teammates should use `npm ci`. Do not create a fabricated lockfile or automatically run `npm audit fix --force`. Review audit findings and agree safe upgrades with the team.

Core tests use the TypeScript compiler and Node assertions to exercise the mock server, validation, tenant isolation, async operations and pricing without UI dependencies. Vitest component tests and Playwright browser tests require installed dependencies; full build/browser results have not been verified in the authoring environment. The screenshot command generates actual synthetic UI screenshots for the user manual after Playwright is installed.

See [test evidence](docs/TEST_EVIDENCE.md) and [known limitations](docs/PROJECT_REPORT.md).

## 4. Connect to the real API

For local integration, copy `.env.example` to `.env`, set `API_PROXY_TARGET` to the agreed local backend URL and run `npm run dev:api`. Real API mode uses same-origin `/api/v1`; Vite's local proxy forwards requests to the backend. Production builds never enable mocks. Deploy `dist/` behind the HTTPS reverse proxy with `/api/v1` and authorized WSS forwarding. Confirm endpoint names and response schema with backend/networking/billing members before integration. See [API_INTEGRATION.md](docs/API_INTEGRATION.md). Do not place real credentials, guest passwords, tickets, host paths, privileged sockets or runtime databases in the frontend or repository.

## 5. Project files

```text
frontend/
  src/
    auth/       session, login, MFA challenge
    admin/      admin dashboard, account controls, quotas, pricing, audit
    billing/    wallet, usage, pricing calculator
    charts/     metric charts
    components/ shared accessible UI components
    hooks/      typed queries and mutation state
    layouts/    responsive navigation and job/command center
    mocks/      MSW handler, isolated demo fixtures, mock state engine
    pages/      user workflows, resource management, settings
    services/   typed HTTP client and validation
    terminal/   xterm.js and noVNC console clients
    vnc/        console gateway notes
    types/      proposed v1 data contracts
    assets/     local artwork notes
  tests/        Vitest/Playwright tests
  scripts/      local fixture and verification tools
  docs/         design, integration, user manual, project report, test evidence
```

## 6. GitHub submission

Clone the actual repository, not the source ZIP as a new repository. Fetch remote branches; switch to the existing `feature/frontend` branch (or create it from `origin/development` only if it does not exist). Copy **only** this `frontend/` directory into the checked-out project. If the feature branch already contains work, inspect and reconcile any collisions rather than replacing files blindly.

After installation/testing, from the repository root:

```bash
git branch --show-current
git status --short
git add -- frontend/
git diff --cached --name-only
git commit -m "Implement Task 6 cloud frontend and mock API"
git push -u origin feature/frontend
```

Open a **draft pull request** from `feature/frontend` into `development`. Do not target or push to `main`. Do not merge your own changes. Include test results and remaining integration requirements. Request review from the team. Only `frontend/` should appear in Files changed. Do not commit node_modules, dist, generated worker, credentials, VM images or databases.

See [design guide](docs/DESIGN_GUIDE.md), [user manual](docs/USER_MANUAL.md), and [project report](docs/PROJECT_REPORT.md).

# chmod777 — Task 6 frontend
Independent frontend for the university cloud platform. React, TypeScript, Vite, TanStack Query, MSW, Monaco, xterm, noVNC and local synthetic console fixtures.

## Run on a fresh checkout
Use Node 22.12+ (22 LTS) or Node 24 LTS. In this directory:

```sh
npm ci
npm run dev
```

Open http://127.0.0.1:5173. The development server installs the matching local MSW worker non-interactively. Demo users are Alice, Bob and Admin; select the named demo button. The initial admin code is 123456. Use only synthetic data. Passwords, reset tokens and MFA enrollment values are kept in the mock account service / transient UI memory, not localStorage. Only the theme preference is persisted in browser storage.

The browser mock is deliberately in-memory. Reloading starts a fresh demonstration; separate browser contexts are not a real shared identity service. Real API mode: `npm run dev:api`. Production builds omit the mock worker and development fixtures. The API contract will need alignment with the team integration.

## Verify
```sh
npm run typecheck
npm test
npm run build
npm audit
npx playwright install chromium
npm run test:e2e
```

For full screenshot and local protocol browser checks, install the fixture dependencies:
```sh
python -m pip install -r scripts/requirements-fixture.txt
```
PowerShell:
```powershell
$env:RUN_CONSOLE_FIXTURES="1"
$env:CAPTURE_SCREENSHOTS="1"
npm run test:e2e
```
Linux/macOS: `RUN_CONSOLE_FIXTURES=1 CAPTURE_SCREENSHOTS=1 npm run test:e2e`.
Playwright starts both the Vite server and the local fixture automatically in this mode. An existing Chromium binary can be selected with PLAYWRIGHT_CHROMIUM_EXECUTABLE.
The supplied fixture is loopback-only; no actual host or guest shell executes.

See `docs/USER_MANUAL.md`, `docs/PROJECT_REPORT.md`, `docs/TEST_EVIDENCE.md`, `docs/evidence/` and `docs/screenshots/`.

## Branch discipline
Replace only the existing repository's frontend/ directory with this frontend/ directory, retaining .gitkeep. Review `git status` before committing; do not merge or push to development/main.

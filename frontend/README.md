# chmod777 — Task 6: Minimal Frontend

A deliberately small React + TypeScript + Vite demo. Six files, three application-code files. No separate source folders, build configuration, Tailwind, or test configuration.

## Run (Node.js 22.13+)

```sh
npm install
npm run dev
```

Open http://localhost:5173. Demo users: `alice`, `bob`, `admin`; all use `DemoCloud!2026`. Admin MFA code: `123456`. These are synthetic demo credentials, not production credentials. Refreshing the browser resets the in-memory demo. New invited accounts are records only and cannot log in until the real invitation backend is implemented.

```sh
npm test
npm run build
```

The install creates `package-lock.json`; commit it with the frontend. The tests exercise only the in-memory API, not the browser or physical infrastructure.

## Three files to explain

- `App.tsx`: React starts here. Login authenticates through `request`, Portal chooses menus according to role, Page loads data, Table displays and filters records, CreateResource submits a configuration.
- `api.ts`: all requests use `request(path, method, body)`. In development, `demo()` returns simulated records scoped to the current synthetic user. Otherwise `fetch` calls `/api/v1` with cookies and a CSRF header. `estimate()` computes demo pricing only. No user identity is passed as an authorization claim.
- `style.css`: sidebar, tables, forms, dashboard, dark theme and mobile layout.

`index.html` is the mounting point, `package.json` lists dependencies and commands, and this README documents usage. Vite uses its defaults.

## Basic demo flows

Sign in as Alice, list and create a VM using an available OS, estimate price, visit Jobs, then start, pause, resume, stop, or delete the VM. Create a container from a local image; save/edit/delete Dockerfiles; search a small demo registry and pull a simulated image. View wallet, usage, activity, OS catalog, networks and job records. Sign out and sign in as Bob: Alice's resources are not visible. Bob has low credits. Sign in as admin, complete MFA, view user accounts, invite records, activate/deactivate/delete users and adjust credits with an audit reason. Real effects do not occur in this demo. Job states are completed immediately in the demo; real jobs must be checked on the Jobs page with Refresh. Monitoring and remote console pages report unavailable services rather than pretend to be connected.

## Real API and limitations

`npm run dev:api` disables mocks, as does `npm run build`. Deploy `dist/` behind the team's HTTPS reverse proxy with same-origin `/api/v1` routes. For local API development use a same-origin reverse proxy. The endpoint names and payloads follow the prior proposed frontend contract, but must be agreed with the backend team. Actual HttpOnly cookies, CSRF enforcement, tenant authorization, gateway access, billing and infrastructure operations are server responsibilities. This is a reduced-scope demo, **not the complete Task 6 specification**. It intentionally omits real xterm/noVNC consoles and local console fixtures, MSW, Monaco, Tailwind, Lucide, Recharts, TanStack Query, full authentication/account flows, file upload and build workflows, full monitoring, live billing, advanced resource and admin operations, and Playwright/browser tests/screenshots. The real integration and physical-server tests are not completed. Retain the earlier fuller version separately if these features are required, and agree the reduced scope and file structure with your team/instructor before final submission. Do not claim full compliance or production readiness.

## GitHub

Work only in `feature/frontend`. Clone the repository, fetch branches, switch to that branch (or create it from `origin/development` if absent). Back up any old frontend outside the repo; replace only your own `frontend/` files with these six. Run the install, tests and build. From repository root:

```sh
git status
git add -A -- frontend/
git diff --cached --name-only
git commit -m "Implement minimal cloud frontend"
git push -u origin feature/frontend
```

Open a reviewed draft pull request targeting `development`, not `main`. The root repository `.gitignore` excludes `node_modules/` and `dist/`. Do not commit credentials or other members' files.

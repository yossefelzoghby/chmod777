# Task 6 verification evidence

Baseline: 7c2433615027ec09e4d75da4758e15aa7c9ad335. Tests executed against the updated frontend on Linux with synthetic data only. Node v24.24.0, npm 11.21.3, local Chromium 131, Python WebSocket/RFB fixtures. The Windows review supplied the original 4/6 Playwright result and 9 audit findings; this updated run was not performed on Windows.

| Check | Result | Terminal evidence |
|---|---|---|
| Clean dependency install (`npm ci`, isolated fresh source copy) | PASS | [fresh-install.txt](evidence/fresh-install.txt) |
| TypeScript (`npm run typecheck`) | PASS | [typecheck-final.txt](evidence/typecheck-final.txt) |
| Original mock API checks | 55/55 PASS | [unit-and-core-final.txt](evidence/unit-and-core-final.txt) |
| Expanded Vitest suite | 10/10 PASS | [unit-and-core-final.txt](evidence/unit-and-core-final.txt) |
| Production build | PASS | [build-final.txt](evidence/build-final.txt) |
| Dependency audit (`npm audit --json`) | 0 reported vulnerabilities after updates; 9 in original report | [before](evidence/audit-before.json), [after](evidence/audit-after.json) |
| Original browser workflows | 6/6 PASS | [original-browser-workflows.txt](evidence/original-browser-workflows.txt) |
| Local fixture protocol checks | 3/3 PASS | [fixture-protocol.txt](evidence/fixture-protocol.txt) |
| Focused console browser workflow | 1/1 PASS, including a nonblank VNC framebuffer | [console-browser.txt](evidence/console-browser.txt) |
| Complete expanded Playwright suite (including screenshots and console fixtures) | 12/12 PASS in 1.7 minutes | [playwright-final.txt](evidence/playwright-final.txt) |
| Actual desktop, mobile and tablet screenshots | 19 PNG captures | [screenshots](screenshots/README.md) |

## Commands

```sh
npm ci
npm run typecheck
npm test
npm run build
npm audit
npx playwright install chromium
python -m pip install -r scripts/requirements-fixture.txt
RUN_CONSOLE_FIXTURES=1 CAPTURE_SCREENSHOTS=1 npm run test:e2e
```

For the execution here, `PLAYWRIGHT_CHROMIUM_EXECUTABLE=/tmp/chromium` selected an available local Chromium binary. The repository does not rely on that path for a normal Playwright setup. On Windows use the environment variable commands in README.md. See the [actual captured screenshot index](screenshots/README.md). Earlier expanded runs and diagnostic console runs are retained in the evidence directory; they contained failures during development and are not presented as final successes.

## Build and audit notes

The former 3.35 MB container workspace chunk is now 8.14 kB (2.99 kB gzip). Monaco loads only in the editor's separate lazy chunk (2,297.34 kB). The console (584.68 kB) and main bundle (687.18 kB) also trigger Vite's 500 kB size warning. This is a route-load optimization, not elimination of all large bundles. No force upgrade or peer dependency override was used. The production build cleans out the development service worker. A clean audit is a point-in-time dependency result, not a guarantee of security.

## Scope and limitations

The evidence covers the enumerated tests, not every possible browser, accessibility criterion, or failure scenario. The UI and service remain independent in-memory mocks; identity/session state is not shared between separate browser contexts and reloads reset synthetic state. Existing list screens still use client-side pagination even though mock list APIs accept server-style parameters. Archive upload validates metadata, not an actual extracted build context. Real backend, host orchestration, network, billing and security integration are outside this review. See the project report for remaining acceptance work. No independent acceptance percentage or production security claim is made.

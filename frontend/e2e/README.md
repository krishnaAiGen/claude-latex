# Editor-mode E2E (Playwright) — Layer 4

End-to-end guards for the cross-cutting editor journeys that unit tests can't
reach (real WebSocket, real Yjs sync, real compile). These are the top-level
guards for the three originally-reported bugs.

## One-time setup

```bash
cd frontend
npm i -D @playwright/test
npx playwright install --with-deps chromium
```

## Running

Requires the full stack up locally (frontend + backend + a project to open):

```bash
# terminal 1: backend (see backend/README or docker-compose.dev.yml)
# terminal 2: frontend dev server
npm run dev
# terminal 3:
npm run test:e2e
```

Environment:

- `E2E_BASE_URL` — default `http://localhost:3000`
- `E2E_PROJECT_URL` — a project's editor URL for a seeded test account, e.g.
  `/editor/<project-id>`. The three enabled specs **skip themselves** when
  this is unset, so `npm run test:e2e` stays green without the stack.
- `E2E_AUTH_TOKEN` — a JWT for the test account; injected into
  `localStorage.academic_os_token` before page load (see `helpers.ts`), so
  specs don't drive the login form. Get one via `POST /api/auth/login`.

Example:

```bash
E2E_PROJECT_URL=/editor/<project-id> E2E_AUTH_TOKEN=<jwt> npm run test:e2e
```

## Specs

| Spec | Guards | Status |
|---|---|---|
| `delete-maintex.spec.ts` | Delete `main.tex` → retarget, compile, **stays deleted after reload** | enabled (skips w/o env) |
| `edit-then-compile-shows-in-pdf.spec.ts` | Typed edits appear in the PDF, twice in a row (staleness repro) | enabled (skips w/o env) |
| `upload-zip-then-compile.spec.ts` | ZIP with own document → smart-delete boilerplate main.tex → compiles ZIP's doc + asset | enabled (skips w/o env) |
| `collaborate-then-ai-compile.spec.ts` | Collaborate → 2nd session → AI edit → PDF compiles | scaffold (`test.fixme`, spends AI credits) |
| `edit-accept-reject.spec.ts` | Accept / reject / Stop mid-run | scaffold (`test.fixme`, spends AI credits) |

The `data-testid` hooks the enabled specs rely on ship in the app:
`editor-panel`, `editor-content`, `compile-button`, `compile-status`,
`file-tree-item-<path>`, `file-delete-<path>`, `new-file-button`,
`pdf-preview`, `upload-errors`, `editor-empty-state`.

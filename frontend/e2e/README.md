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

Set `E2E_BASE_URL` (default `http://localhost:3000`) and `E2E_PROJECT_URL`
(a project's editor URL for a seeded test account) in the environment.

## Specs

| Spec | Guards | Bug |
|---|---|---|
| `collaborate-then-ai-compile.spec.ts` | Collaborate → 2nd session → AI edit → PDF compiles; text identical across clients | 🐞 #1 |
| `delete-maintex.spec.ts` | Delete `main.tex`, create `chapter1.tex`, no loop, compile works | 🐞 #2 |
| `edit-accept-reject.spec.ts` | Accept / reject / delete-and-replace-in-place / Stop mid-run | 🐞 #3 |

> These are scaffolds with the journeys and assertions written against
> `data-testid` hooks. Fill in / adjust the selectors to match the actual DOM,
> then remove the `test.fixme(...)` guard at the top of each spec.

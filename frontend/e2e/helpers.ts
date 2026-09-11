import { type Page, expect } from "@playwright/test";

export const PROJECT_URL = process.env.E2E_PROJECT_URL ?? "/editor/TEST_PROJECT";

/**
 * Seed auth before the app boots. The app reads the JWT from localStorage
 * (`academic_os_token`), so an E2E_AUTH_TOKEN env var lets specs run against
 * a seeded test account without driving the login form. Optionally pass the
 * serialized user object via E2E_AUTH_USER.
 */
export async function bootstrapAuth(page: Page): Promise<void> {
  const token = process.env.E2E_AUTH_TOKEN;
  if (!token) return;
  // The stored user object matters: the compile_status handler compares
  // `triggered_by === store.user.id` — with no stored user, the app treats
  // its OWN compile results as a peer's and never leaves "compiling".
  let user = process.env.E2E_AUTH_USER ?? "";
  if (!user) {
    const me = await page.request.get(`${API_URL}/api/auth/me`, {
      headers: { Authorization: `Bearer ${token}` },
    });
    if (me.ok()) {
      const body = await me.json();
      user = JSON.stringify(body.user ?? body);
    }
  }
  await page.addInitScript(
    ([t, u]) => {
      localStorage.setItem("academic_os_token", t);
      if (u) localStorage.setItem("academic_os_user", u);
    },
    [token, user],
  );
}

export const API_URL = process.env.E2E_API_URL ?? "http://localhost:8000";

const PROJECT_ID = PROJECT_URL.split("/").filter(Boolean).pop() ?? "";

const BOILERPLATE_MAIN = String.raw`\documentclass{article}
\begin{document}
Boilerplate seed for e2e runs.
\end{document}
`;

/**
 * Reset the shared e2e project to a known state via the backend API:
 * exactly one file, a boilerplate main.tex. Specs run sequentially against
 * the same project, so each starts from this baseline.
 */
export async function resetProject(page: Page): Promise<void> {
  const token = process.env.E2E_AUTH_TOKEN;
  if (!token) return;
  const headers = { Authorization: `Bearer ${token}` };

  const tree = await page.request.get(`${API_URL}/api/projects/${PROJECT_ID}/files`, { headers });
  if (tree.ok()) {
    const { files } = (await tree.json()) as { files: { path: string; type: string }[] };
    const flat: string[] = [];
    const walk = (nodes: { path: string; type: string; children?: never[] }[]) => {
      for (const n of nodes) {
        if (n.type === "file") flat.push(n.path);
        else walk((n as { children?: never[] }).children ?? []);
      }
    };
    walk(files as never[]);
    for (const path of flat) {
      if (path === "main.tex") continue;
      await page.request.delete(
        `${API_URL}/api/projects/${PROJECT_ID}/files/${encodeURIComponent(path)}`,
        { headers },
      );
    }
  }
  const put = await page.request.put(
    `${API_URL}/api/projects/${PROJECT_ID}/files/main.tex`,
    { headers, data: { content: BOILERPLATE_MAIN } },
  );
  expect(put.ok()).toBeTruthy();
}

export async function openProject(page: Page): Promise<void> {
  await bootstrapAuth(page);
  await resetProject(page);
  await page.goto(PROJECT_URL);
  await expect(page.getByTestId("editor-panel")).toBeVisible({ timeout: 15_000 });
}

/** Wait for the WS to connect + collab sync so compiles are accepted. */
export async function waitForEditorReady(page: Page): Promise<void> {
  await expect(page.getByTestId("editor-content")).toBeVisible({ timeout: 15_000 });
  // Give the Yjs handshake a beat; the compile path works pre-sync too, but
  // waiting avoids racing the initial file load in assertions.
  await page.waitForTimeout(1500);
}

/** Create a new file via the sidebar's new-file flow. */
export async function createFile(page: Page, name: string): Promise<void> {
  await page.getByTestId("new-file-button").click();
  await page.getByPlaceholder(/file name/i).fill(name);
  await page.keyboard.press("Enter");
  await expect(page.getByTestId(`file-tree-item-${name}`)).toBeVisible({ timeout: 10_000 });
}

/** Compile and wait for a terminal status. Returns the final status text. */
export async function compileAndWait(page: Page): Promise<string> {
  await page.getByTestId("compile-button").click();
  const status = page.getByTestId("compile-status");
  // Real latexmk; a cold TeX cache or a queued compile can take a while.
  await expect(status).toHaveText(/success|error/, { timeout: 120_000 });
  return (await status.textContent()) ?? "";
}

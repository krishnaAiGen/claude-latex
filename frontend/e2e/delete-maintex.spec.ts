import { test, expect } from "@playwright/test";
import { openProject, waitForEditorReady, createFile, compileAndWait } from "./helpers";

/**
 * 🐞 Bug #2 journey: "I deleted main.tex and created another .tex file, and my
 * React loop started searching for main.tex."
 *
 * Guards that after deleting main.tex the editor + compiler retarget cleanly with
 * no error loop, and — the resurrection half — that main.tex STAYS deleted after
 * a compile and a hard reload.
 *
 * Requires the full local stack + E2E_PROJECT_URL (+ E2E_AUTH_TOKEN) — see e2e/README.md.
 */
test.skip(
  !process.env.E2E_PROJECT_URL,
  "Set E2E_PROJECT_URL (and E2E_AUTH_TOKEN) with the local stack running.",
);

// Real latexmk compiles: the first run on a cold TeX installation can build
// font caches and take minutes.
test.setTimeout(180_000);

test("deleting main.tex retargets, compiles, and stays deleted after reload", async ({ page }) => {
  const errors: string[] = [];
  page.on("console", (m) => {
    if (m.type() === "error") errors.push(m.text());
  });

  await openProject(page);
  await waitForEditorReady(page);

  // Create a second .tex so the project isn't left empty.
  await createFile(page, "chapter1.tex");

  // Delete main.tex (the delete uses window.confirm).
  page.once("dialog", (d) => d.accept());
  await page.getByTestId("file-tree-item-main.tex").hover();
  await page.getByTestId("file-delete-main.tex").click();
  // Authoritative delete does S3 + cache + collab purge + snapshot + a
  // primary-tex resolution round trip before responding — allow for it.
  await expect(page.getByTestId("file-tree-item-main.tex")).toHaveCount(0, { timeout: 20_000 });

  // Switch to the surviving file and compile — must succeed, no main.tex loop.
  await page.getByTestId("file-tree-item-chapter1.tex").click();
  await page.getByTestId("editor-content").click();
  await page.keyboard.type("\\documentclass{article}\\begin{document}Hi\\end{document}");
  const status = await compileAndWait(page);
  expect(status).toMatch(/success/);

  // Resurrection guard: after the compile (which used to write main.tex back
  // to S3) and a hard reload (which used to rehydrate it from the CRDT
  // snapshot), main.tex must still be gone.
  await page.reload();
  await expect(page.getByTestId("editor-panel")).toBeVisible({ timeout: 15_000 });
  await expect(page.getByTestId("file-tree-item-chapter1.tex")).toBeVisible({ timeout: 10_000 });
  await expect(page.getByTestId("file-tree-item-main.tex")).toHaveCount(0);

  // No flood of "main.tex not found" errors (the loop symptom).
  const mainTexErrors = errors.filter((e) => /main\.tex/i.test(e));
  expect(mainTexErrors.length, mainTexErrors.join("\n")).toBeLessThan(2);
});

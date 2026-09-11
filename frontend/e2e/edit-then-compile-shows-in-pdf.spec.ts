import { test, expect } from "@playwright/test";
import { openProject, waitForEditorReady, compileAndWait } from "./helpers";

/**
 * 🐞 Bug: "whenever I put something in the LaTeX editor and compile, it
 * doesn't appear in the PDF — sometimes it appears, sometimes it doesn't."
 *
 * Guards the save → compile → PDF pipeline end to end, twice in a row (the
 * second round catches staleness bugs the first round can't — S3 rollback,
 * missed cache-bust, wrong second-pass target).
 *
 * Requires the full local stack + E2E_PROJECT_URL (+ E2E_AUTH_TOKEN).
 */
test.skip(
  !process.env.E2E_PROJECT_URL,
  "Set E2E_PROJECT_URL (and E2E_AUTH_TOKEN) with the local stack running.",
);

// Real latexmk compiles: the first run on a cold TeX installation can build
// font caches and take minutes.
test.setTimeout(180_000);

test("typed edits appear in the compiled PDF, twice in a row", async ({ page }) => {
  await openProject(page);
  await waitForEditorReady(page);

  const sentinel1 = `SentinelAlpha${Date.now() % 100000}`;
  const sentinel2 = `SentinelBeta${Date.now() % 100000}`;

  // Round 1: replace the document body with sentinel 1 and compile.
  await page.getByTestId("editor-content").click();
  await page.keyboard.press(process.platform === "darwin" ? "Meta+a" : "Control+a");
  await page.keyboard.type(
    `\\documentclass{article}\\begin{document}${sentinel1}\\end{document}`,
  );
  let status = await compileAndWait(page);
  expect(status).toMatch(/success/);
  await expect(
    page.getByTestId("pdf-preview").getByText(sentinel1),
  ).toBeVisible({ timeout: 30_000 });

  // Round 2: type immediately and recompile — the fresh edit must appear
  // (this is the intermittent-staleness repro: debounce windows, S3
  // writeback races, PDF cache-busting).
  await page.getByTestId("editor-content").click();
  await page.keyboard.press(process.platform === "darwin" ? "Meta+a" : "Control+a");
  await page.keyboard.type(
    `\\documentclass{article}\\begin{document}${sentinel2}\\end{document}`,
  );
  status = await compileAndWait(page);
  expect(status).toMatch(/success/);
  await expect(
    page.getByTestId("pdf-preview").getByText(sentinel2),
  ).toBeVisible({ timeout: 30_000 });
  await expect(page.getByTestId("pdf-preview").getByText(sentinel1)).toHaveCount(0);
});

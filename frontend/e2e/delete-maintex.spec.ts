import { test, expect, type Page } from "@playwright/test";

/**
 * 🐞 Bug #2 journey: "I deleted main.tex and created another .tex file, and my
 * React loop started searching for main.tex."
 *
 * Guards that after deleting main.tex the editor + compiler retarget cleanly with
 * no error loop.
 *
 * SCAFFOLD: adjust selectors, then remove test.fixme below.
 */
test.fixme(true, "Fill in selectors + seeded test project, then enable.");

const PROJECT_URL = process.env.E2E_PROJECT_URL ?? "/editor/TEST_PROJECT";

async function openProject(page: Page) {
  await page.goto(PROJECT_URL);
  await expect(page.getByTestId("editor-panel")).toBeVisible();
}

test("deleting main.tex retargets to another .tex without looping", async ({ page }) => {
  const errors: string[] = [];
  page.on("console", (m) => {
    if (m.type() === "error") errors.push(m.text());
  });

  await openProject(page);

  // Create a second .tex so the project isn't left empty.
  await page.getByTestId("new-file-button").click();
  await page.getByPlaceholder(/file name/i).fill("chapter1.tex");
  await page.keyboard.press("Enter");

  // Delete main.tex (the delete uses window.confirm).
  page.once("dialog", (d) => d.accept());
  await page.getByTestId("file-tree-item-main.tex").getByRole("button", { name: /delete/i }).click();

  // Switch to the surviving file and compile — must succeed, no main.tex loop.
  await page.getByTestId("file-tree-item-chapter1.tex").click();
  await page.getByTestId("editor-content").click();
  await page.keyboard.type("\\documentclass{article}\\begin{document}Hi\\end{document}");
  await page.getByTestId("compile-button").click();
  await expect(page.getByTestId("compile-status")).toHaveText(/success/i, {
    timeout: 30_000,
  });

  // No flood of "main.tex not found" errors (the loop symptom).
  const mainTexErrors = errors.filter((e) => /main\.tex/i.test(e));
  expect(mainTexErrors.length, mainTexErrors.join("\n")).toBeLessThan(2);
});

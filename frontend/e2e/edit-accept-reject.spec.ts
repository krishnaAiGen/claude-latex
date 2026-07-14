import { test, expect, type Page } from "@playwright/test";

/**
 * 🐞 Bug #3 journey: "AI writes the right thing, but deleting that and adding in
 * its place becomes a problem." Plus the Stop-mid-run retry path that the backend
 * fix (clear_resolved on cancel_chat) addresses.
 *
 * SCAFFOLD: adjust selectors, then remove test.fixme below.
 */
test.fixme(true, "Fill in selectors + seeded test project, then enable.");

const PROJECT_URL = process.env.E2E_PROJECT_URL ?? "/editor/TEST_PROJECT";

async function openProject(page: Page) {
  await page.goto(PROJECT_URL);
  await expect(page.getByTestId("editor-panel")).toBeVisible();
}

async function askAI(page: Page, prompt: string) {
  await page.getByTestId("chat-input").fill(prompt);
  await page.getByTestId("chat-send").click();
}

test("accept an AI edit, then replace that exact text with a new AI edit", async ({ page }) => {
  await openProject(page);

  await askAI(page, "Insert a placeholder sentence in the introduction.");
  await page.getByRole("button", { name: /^accept$/i }).click();
  await expect(page.getByTestId("editor-content")).toContainText(/placeholder/i);

  // Now replace that inserted text — the delete-then-replace-in-place case.
  await askAI(page, "Replace that placeholder sentence with a real one about transformers.");
  await page.getByRole("button", { name: /^accept$/i }).click();
  await expect(page.getByTestId("editor-content")).not.toContainText(/placeholder/i);
  await expect(page.getByTestId("editor-content")).toContainText(/transformer/i);
});

test("Stop mid-run, then re-request the same edit — card appears again (not silently dropped)", async ({ page }) => {
  await openProject(page);

  await askAI(page, "Rewrite the abstract to be more concise.");
  await page.getByTestId("chat-stop").click(); // abort mid-run

  // Re-issue the identical instruction. The backend must NOT suppress it as
  // "already handled" (the resolved-edits Stop-leak). A card must appear.
  await askAI(page, "Rewrite the abstract to be more concise.");
  await expect(page.getByRole("button", { name: /^accept$/i })).toBeVisible({
    timeout: 30_000,
  });
});

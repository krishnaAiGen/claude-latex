import { test, expect, type Page } from "@playwright/test";

/**
 * 🐞 Bug #1 journey: "After I hit Collaborate and invited others, the AI writing
 * was not being compiled."
 *
 * Guards that with a second collaborator connected, an AI edit still compiles and
 * the PDF updates — and that both clients converge on the same text.
 *
 * SCAFFOLD: adjust selectors to the real DOM, then remove test.fixme below.
 */
test.fixme(true, "Fill in selectors + seeded test project, then enable.");

const PROJECT_URL = process.env.E2E_PROJECT_URL ?? "/editor/TEST_PROJECT";

async function openProject(page: Page) {
  await page.goto(PROJECT_URL);
  await expect(page.getByTestId("editor-panel")).toBeVisible();
}

test("AI edit compiles while a collaborator is connected", async ({ browser }) => {
  const ownerCtx = await browser.newContext();
  const peerCtx = await browser.newContext();
  const owner = await ownerCtx.newPage();
  const peer = await peerCtx.newPage();

  await openProject(owner);

  // Owner enables collaboration and invites.
  await owner.getByRole("button", { name: /collaborate|share/i }).click();
  await owner.getByPlaceholder(/email/i).fill("peer@example.com");
  await owner.getByRole("button", { name: /invite/i }).click();

  // Peer joins the same project (in a real run, follow the invite link).
  await openProject(peer);

  // Owner asks the AI to edit, then accepts the proposed change.
  await owner.getByTestId("chat-input").fill("Add a sentence to the introduction.");
  await owner.getByTestId("chat-send").click();
  await owner.getByRole("button", { name: /^accept$/i }).click();

  // Compile and assert the PDF actually refreshes (the bug: it never did).
  await owner.getByTestId("compile-button").click();
  await expect(owner.getByTestId("compile-status")).toHaveText(/success/i, {
    timeout: 30_000,
  });

  // Invariant: both clients see identical editor text after quiescence.
  const ownerText = await owner.getByTestId("editor-content").innerText();
  await expect
    .poll(async () => peer.getByTestId("editor-content").innerText())
    .toBe(ownerText);

  await ownerCtx.close();
  await peerCtx.close();
});

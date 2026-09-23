/**
 * Code mode end-to-end, in a real browser.
 *
 * Boots the workspace, checks the sandbox starts, the tree renders, the
 * terminal attaches to a live shell, the agent raises an approval card, and
 * clicking Allow lands the edit on disk and in the tree.
 *
 * Needs the whole stack up, because the point is to exercise the real one:
 *
 *   orchestrator  :8900  (needs Docker + the sagittra-sandbox image)
 *   backend       :8000  CODE_MODE=true, CORS_ORIGINS includes localhost:3100
 *   frontend      :3100  `next build && next start` — the dev server's
 *                        streaming RSC responses never settle a navigation,
 *                        so Playwright cannot drive it
 *
 * Run:
 *     node e2e/code-mode.e2e.mjs
 *
 * It talks to the local `codemode_test` database directly to set up a verified,
 * credited user — signup alone leaves the account behind an emailed OTP.
 */
import { chromium } from "playwright";
import { execSync } from "node:child_process";

const APP = "http://localhost:3100";
const API = "http://localhost:8000/api";
const PW = "TestPassword123!";
const EMAIL = "codemode-ui@example.com";

const results = [];
const check = (name, ok, info = "") => {
  results.push({ name, ok, info });
  console.log(`  ${ok ? "PASS" : "FAIL"}  ${name}${ok ? "" : `  ${info}`}`);
};

async function api(path, method = "GET", body, token) {
  const res = await fetch(API + path, {
    method,
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: body ? JSON.stringify(body) : undefined,
  });
  const text = await res.text();
  return { status: res.status, body: text ? JSON.parse(text) : {} };
}

console.log("== fixture: user + code project ==");
await api("/auth/signup", "POST", {
  email: EMAIL, password: PW, name: "UI Tester",
  how_heard: "other", referral_detail: "test",
  organization: "Test Org", role: "researcher",
});
execSync(
  `psql -h localhost -d codemode_test -q -c "UPDATE users SET is_verified=true, plan='pro', ` +
  `monthly_credit_grant=13000, bonus_credits=5000, cycle_anchor=now() WHERE email='${EMAIL}';` +
  `DELETE FROM projects WHERE user_id=(SELECT id FROM users WHERE email='${EMAIL}');"`,
);
const login = await api("/auth/login", "POST", { email: EMAIL, password: PW });
const token = login.body.token || login.body.access_token;
if (!token) { console.error("cannot authenticate", login); process.exit(2); }

const created = await api("/projects", "POST", { name: "UI Code Demo", source: "code" }, token);
const projectId = created.body.project?.id;
console.log(`  project=${projectId}`);

const browser = await chromium.launch();
process.on("exit", () => { try { browser.close(); } catch {} });
const page = await browser.newPage({ viewport: { width: 1500, height: 900 } });

const consoleErrors = [];
page.on("console", (m) => { if (m.type() === "error") consoleErrors.push(m.text()); });
page.on("pageerror", (e) => consoleErrors.push(String(e)));

// Seed auth before any app code runs.
await page.addInitScript(
  ([t, u]) => {
    localStorage.setItem("academic_os_token", t);
    localStorage.setItem("academic_os_user", u);
  },
  [token, JSON.stringify({ id: "x", email: EMAIL, name: "UI Tester" })],
);

console.log("\n== open the workspace ==");
// "commit" not "load": Next's dev server streams the RSC payload and keeps the
// navigation open, so waiting for load never settles. We assert on rendered
// content below, which is the real signal anyway.
await page.goto(`${APP}/code/${projectId}`, { waitUntil: "domcontentloaded", timeout: 120000 });
await page.waitForTimeout(3000);

const booting = await page.getByText(/Starting your sandbox/i).isVisible().catch(() => false);
const alreadyUp = await page.getByText("Agent", { exact: true }).isVisible().catch(() => false);
check("shows a boot state or goes straight to a warm workspace", booting || alreadyUp,
      "neither booting indicator nor workspace");

// Cold container boot.
await page.getByText("UI Code Demo").first().waitFor({ timeout: 150000 }).catch(() => {});
const treeVisible = await page.getByText("UI Code Demo").first().isVisible().catch(() => false);
check("workspace renders after the sandbox is ready", treeVisible, "file tree header missing");

const agentVisible = await page.getByText("Agent", { exact: true }).isVisible().catch(() => false);
check("agent panel renders", agentVisible);

const terminalVisible = await page.getByRole("button", { name: /terminal/i }).first()
  .isVisible().catch(() => false);
check("terminal tab renders", terminalVisible);

// Shell additions the mockup calls for, all backed by real data.
const branchVisible = await page.getByText("main", { exact: true }).first()
  .waitFor({ timeout: 30000 }).then(() => true).catch(() => false);
check("branch chip renders", branchVisible);
// "Sandbox" in the DOM; the panel heading is uppercased in CSS.
const meterVisible = await page.getByText("Sandbox", { exact: true }).first()
  .isVisible().catch(() => false);
check("sandbox meters render", meterVisible);
const cpuVisible = await page.getByText("CPU").first().isVisible().catch(() => false);
check("cpu meter renders", cpuVisible);
const modelVisible = await page.getByText(/glm|deepseek|claude|gemini|kimi|mimo/i).first().isVisible().catch(() => false);
check("model picker shows a real model", modelVisible);

console.log("\n== terminal attaches ==");
await page.waitForTimeout(8000);
const termMounted = await page.locator(".xterm-screen").first().isVisible().catch(() => false);
check("xterm viewport mounted", termMounted);
const rows = await page.locator(".xterm-rows").first().innerText().catch(() => "");
check("terminal attached to a live shell", /[$#]\s*$|@|:\/workspace/.test(rows.trim()),
      `rows: ${JSON.stringify(rows.slice(0, 160))}`);
check("no protocol control frames leak into the terminal", !/\{"cursor"/.test(rows),
      `rows: ${JSON.stringify(rows.slice(0, 160))}`);

console.log("\n== agent: prompt -> approval card -> file lands ==");
const input = page.getByPlaceholder(/Queue another message/i);
await input.waitFor({ timeout: 60000 });
// Playwright's post-action navigation wait never settles against the streaming
// dev server, so drive the field directly and dispatch the events React needs.
await input.evaluate((el, text) => {
  const setter = Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, "value").set;
  setter.call(el, text);
  el.dispatchEvent(new Event("input", { bubbles: true }));
}, "Create a file named ui_demo.txt containing exactly: hello-from-ui. Do not run anything.");
await input.press("Enter", { noWaitAfter: true });

const card = page.getByText(/wants to edit/i);
const sawCard = await card.waitFor({ timeout: 120000 }).then(() => true).catch(() => false);
check("approval card appears for the agent's edit", sawCard, "no approval card within 120s");

if (sawCard) {
  const resource = await page.locator("li.c-mono").first().innerText().catch(() => "");
  check("card names the file being edited", resource.includes("ui_demo"), `resource shown: ${resource}`);
  await page.getByRole("button", { name: "Allow once" }).click({ noWaitAfter: true });

  const landed = await page
    .waitForFunction(
      async ([pid, t]) => {
        const r = await fetch(`http://localhost:8000/api/code/projects/${pid}/files`, {
          headers: { Authorization: `Bearer ${t}` },
        });
        const b = await r.json();
        return (b.files || []).some((f) => f.path === "ui_demo.txt");
      },
      [projectId, token],
      { timeout: 90000, polling: 3000 },
    )
    .then(() => true)
    .catch(() => false);
  check("approved edit lands in the sandbox", landed, "ui_demo.txt never appeared");

  // Scoped to the explorer: the filename also appears in the agent's EDIT
  // card, and an ambiguous locator fails strict mode rather than the assertion.
  const explorer = page.locator("aside").first();
  const inTree = await explorer.getByText("ui_demo.txt")
    .waitFor({ timeout: 30000 }).then(() => true).catch(() => false);
  check("new file shows up in the tree", inTree, "not visible in tree");
}

await page.screenshot({ path: "/private/tmp/claude-501/-Users-krishnayadav-Documents-test-projects-claude-latex/9c3d1b2a-1907-4419-91cb-fb0a57946e86/scratchpad/code-mode.png", fullPage: false });
console.log("\n  screenshot -> scratchpad/code-mode.png");

const realErrors = consoleErrors.filter(
  (e) => !/favicon|sentry|Download the React DevTools|net::ERR_/i.test(e),
);
check("no unexpected console errors", realErrors.length === 0, realErrors.slice(0, 3).join(" | "));

await browser.close();

const failed = results.filter((r) => !r.ok);
console.log(`\n${"=".repeat(60)}`);
console.log(`PASSED ${results.length - failed.length}   FAILED ${failed.length}`);
failed.forEach((f) => console.log(`  FAILED: ${f.name}  ${f.info}`));
process.exit(failed.length ? 1 : 0);

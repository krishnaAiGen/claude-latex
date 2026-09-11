import { test, expect } from "@playwright/test";
import JSZip from "jszip";
import { openProject, waitForEditorReady, compileAndWait } from "./helpers";

/**
 * 🐞 Bug: "when I upload a ZIP, the file doesn't get compiled."
 *
 * Guards the whole upload → compile pipeline:
 *  - ZIP with its own document (paper.tex + a GIF asset) uploads cleanly;
 *  - the boilerplate main.tex is smart-deleted (ZIP brings a \documentclass
 *    document to the root and no main.tex of its own);
 *  - the next compile targets the ZIP's document and succeeds with the asset.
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

// 1x1 transparent GIF.
const GIF_BYTES = Buffer.from(
  "R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7",
  "base64",
);

const PAPER_TEX = String.raw`\documentclass{article}
\usepackage{graphicx}
\begin{document}
Uploaded-zip-sentinel
\includegraphics[width=1cm]{figure.gif}
\end{document}
`;

test("uploading a ZIP with its own document compiles that document", async ({ page }) => {
  await openProject(page);
  await waitForEditorReady(page);

  const zip = new JSZip();
  zip.file("paper.tex", PAPER_TEX);
  zip.file("figure.gif", GIF_BYTES);
  const zipBuffer = await zip.generateAsync({ type: "nodebuffer" });

  // The hidden upload input accepts .zip; feed it directly.
  await page.setInputFiles('input[type="file"][accept*=".zip"]', {
    name: "paper-bundle.zip",
    mimeType: "application/zip",
    buffer: zipBuffer,
  });

  // Extracted files appear in the tree; boilerplate main.tex is gone.
  await expect(page.getByTestId("file-tree-item-paper.tex")).toBeVisible({ timeout: 15_000 });
  await expect(page.getByTestId("file-tree-item-figure.gif")).toBeVisible();
  await expect(page.getByTestId("file-tree-item-main.tex")).toHaveCount(0, { timeout: 10_000 });
  // No failure banner.
  await expect(page.getByTestId("upload-errors")).toHaveCount(0);

  // Compile — target resolution must pick paper.tex (no main.tex left).
  const status = await compileAndWait(page);
  expect(status).toMatch(/success/);

  // The PDF preview rendered the ZIP's document (text layer carries the sentinel).
  await expect(
    page.getByTestId("pdf-preview").getByText("Uploaded-zip-sentinel"),
  ).toBeVisible({ timeout: 30_000 });
});

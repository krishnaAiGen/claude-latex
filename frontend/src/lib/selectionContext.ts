// Helpers for capturing the text surrounding a user's selection, so the chat
// "Ask with AI" question path can send the selected passage plus a bounded
// window of context (instead of the whole document). See useChat.ts /
// answer_question on the backend.

/**
 * Expand `selected` with ±`extraWords` words of surrounding context, located
 * within `fullText` by substring match. Used for the PDF path, where we only
 * have the page's rendered text (no character offsets). Falls back to the
 * normalized selection alone when the selection can't be located.
 */
export function expandWithContext(selected: string, fullText: string, extraWords = 5): string {
  const normPage = fullText.replace(/\s+/g, " ");
  const normSel = selected.replace(/\s+/g, " ").trim();
  const idx = normPage.indexOf(normSel);
  if (idx < 0) return normSel;

  const before = normPage.slice(0, idx);
  const after = normPage.slice(idx + normSel.length);

  const wordsBefore = before.trim().split(/\s+/);
  const prefix = wordsBefore.slice(-extraWords).join(" ");

  const wordsAfter = after.trim().split(/\s+/);
  const suffix = wordsAfter.slice(0, extraWords).join(" ");

  return [prefix, normSel, suffix].filter(Boolean).join(" ").trim();
}

/**
 * Expand a selection given its exact character offsets within `fullText`.
 * Used for the .tex editor path, where CodeMirror gives us precise `from`/`to`
 * offsets — more reliable than substring matching when a phrase repeats.
 * Returns `prefix + selection + suffix` where prefix/suffix are up to
 * `extraWords` words on each side.
 */
export function expandWithOffsets(fullText: string, from: number, to: number, extraWords = 50): string {
  const selection = fullText.slice(from, to).replace(/\s+/g, " ").trim();
  const before = fullText.slice(0, from);
  const after = fullText.slice(to);

  const prefix = before.trim().split(/\s+/).slice(-extraWords).join(" ");
  const suffix = after.trim().split(/\s+/).slice(0, extraWords).join(" ");

  return [prefix, selection, suffix].filter(Boolean).join(" ").trim();
}

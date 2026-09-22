/**
 * Reconstruct a file's pre-change content from the working tree plus its
 * unified patch.
 *
 * The diff view needs the "before" text, and asking the sandbox for it would
 * be another round trip per file. The patch we already fetched for the tree
 * badges contains everything required: each hunk states where it sits in the
 * new file and what the old side looked like, so walking the current content
 * and swapping each hunk's new-side lines for its old-side lines rebuilds the
 * original exactly.
 *
 * Returns null when the patch cannot be trusted to line up (a binary file, a
 * malformed hunk, offsets past the end of the document) — callers should then
 * show the file without a diff rather than a wrong one.
 */
const HUNK = /^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@/;

export function originalFromPatch(current: string, patch: string): string | null {
  if (!patch || patch.includes("Binary files")) return null;

  const currentLines = current.split("\n");
  const patchLines = patch.split("\n");
  const out: string[] = [];
  // 0-based index into currentLines of the next line not yet copied.
  let cursor = 0;

  let i = 0;
  let sawHunk = false;

  while (i < patchLines.length) {
    const match = HUNK.exec(patchLines[i]);
    if (!match) { i += 1; continue; }
    sawHunk = true;

    const newStart = parseInt(match[3], 10);
    const newCount = match[4] === undefined ? 1 : parseInt(match[4], 10);
    // Hunk line numbers are 1-based; a "+0,0" hunk (pure deletion at the top
    // of a file) starts at 0 and must not walk the cursor backwards.
    const hunkStart = Math.max(0, newStart - 1);
    if (hunkStart < cursor || hunkStart > currentLines.length) return null;

    // Unchanged run before this hunk.
    out.push(...currentLines.slice(cursor, hunkStart));

    i += 1;
    let consumedNew = 0;
    while (i < patchLines.length && !HUNK.test(patchLines[i])) {
      const line = patchLines[i];
      // A truncated final line, or the "\ No newline at end of file" marker.
      if (line === "" && i === patchLines.length - 1) { i += 1; continue; }
      if (line.startsWith("\\")) { i += 1; continue; }

      const kind = line[0];
      const text = line.slice(1);
      if (kind === " ") {
        out.push(text);
        consumedNew += 1;
      } else if (kind === "-") {
        // Present in the original, absent now.
        out.push(text);
      } else if (kind === "+") {
        // Added since; skip it in the original, but it occupies a line here.
        consumedNew += 1;
      } else {
        // Anything else means we are no longer inside hunk body (a new file
        // header, say) — stop consuming this hunk.
        break;
      }
      i += 1;
    }

    if (consumedNew !== newCount) {
      // The patch does not describe the document we are holding; refuse rather
      // than emit a plausible-looking but wrong "before".
      return null;
    }
    cursor = hunkStart + newCount;
  }

  if (!sawHunk) return null;
  if (cursor > currentLines.length) return null;
  out.push(...currentLines.slice(cursor));
  return out.join("\n");
}

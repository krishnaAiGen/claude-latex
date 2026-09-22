/**
 * `originalFromPatch` rebuilds the "before" text the diff view needs from the
 * working tree plus git's patch, so showing a diff costs no extra round trip.
 *
 * It has to be exactly right or the editor shows a plausible-looking but wrong
 * diff, which is worse than showing none — hence the refuse-on-mismatch cases
 * below. The fixtures are real patches captured from `vcs/diff?mode=git`
 * running against a live sandbox.
 */
import { describe, expect, it } from "vitest";

import { originalFromPatch } from "../diffOriginal";

describe("originalFromPatch", () => {
  it("rebuilds a modified file", () => {
    const patch = [
      "diff --git a/src/demo.txt b/src/demo.txt",
      "index de98044..4a0244b 100644",
      "--- a/src/demo.txt",
      "+++ b/src/demo.txt",
      "@@ -1,3 +1,4 @@",
      " a",
      "-b",
      "+CHANGED",
      " c",
      "+d",
      "",
    ].join("\n");
    expect(originalFromPatch("a\nCHANGED\nc\nd\n", patch)).toBe("a\nb\nc\n");
  });

  it("treats an added file as having an empty original", () => {
    const patch = [
      "diff --git a/extra.txt b/extra.txt",
      "new file mode 100644",
      "index 0000000..3e75765",
      "--- /dev/null",
      "+++ b/extra.txt",
      "@@ -0,0 +1 @@",
      "+new",
      "",
    ].join("\n");
    expect(originalFromPatch("new\n", patch)).toBe("");
  });

  it("handles several hunks and preserves the untouched tail", () => {
    const current = ["one", "TWO", "three", "four", "FIVE", "six", "seven"].join("\n");
    const patch = [
      "@@ -1,3 +1,3 @@",
      " one",
      "-two",
      "+TWO",
      " three",
      // Starts at line 4 ("four"), not 5 — the header must agree with the body.
      "@@ -4,3 +4,3 @@",
      " four",
      "-five",
      "+FIVE",
      " six",
    ].join("\n");
    expect(originalFromPatch(current, patch)).toBe(
      ["one", "two", "three", "four", "five", "six", "seven"].join("\n"),
    );
  });

  it("handles a pure deletion", () => {
    const patch = ["@@ -1,3 +1,2 @@", " a", "-b", " c"].join("\n");
    expect(originalFromPatch("a\nc", patch)).toBe("a\nb\nc");
  });

  it("handles a pure insertion", () => {
    const patch = ["@@ -1,2 +1,3 @@", " a", "+b", " c"].join("\n");
    expect(originalFromPatch("a\nb\nc", patch)).toBe("a\nc");
  });

  it("ignores the no-newline-at-eof marker", () => {
    const patch = [
      "@@ -1,2 +1,2 @@",
      " a",
      "-b",
      "\\ No newline at end of file",
      "+B",
      "\\ No newline at end of file",
    ].join("\n");
    expect(originalFromPatch("a\nB", patch)).toBe("a\nb");
  });

  // ── refusals ───────────────────────────────────────────────────────────
  it("refuses a binary patch", () => {
    expect(originalFromPatch("x", "Binary files a/x and b/x differ")).toBeNull();
  });

  it("refuses an empty patch", () => {
    expect(originalFromPatch("a\nb", "")).toBeNull();
  });

  it("refuses a patch with no hunks", () => {
    expect(originalFromPatch("a\nb", "diff --git a/x b/x\nindex 111..222 100644")).toBeNull();
  });

  it("refuses when the hunk does not describe the document we hold", () => {
    // Claims four new-side lines; the body only accounts for two.
    const patch = ["@@ -1,2 +1,4 @@", " a", "+b"].join("\n");
    expect(originalFromPatch("a\nb", patch)).toBeNull();
  });

  it("refuses when a hunk starts past the end of the document", () => {
    const patch = ["@@ -50,1 +50,1 @@", " a"].join("\n");
    expect(originalFromPatch("a\nb", patch)).toBeNull();
  });

  it("refuses overlapping or out-of-order hunks", () => {
    const patch = [
      "@@ -5,1 +5,1 @@",
      " e",
      "@@ -1,1 +1,1 @@",
      " a",
    ].join("\n");
    expect(originalFromPatch("a\nb\nc\nd\ne\nf", patch)).toBeNull();
  });
});

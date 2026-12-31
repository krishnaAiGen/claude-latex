import type { UnifiedReview } from "@/lib/types";

/** The approval card carried by an `edit_review` event, on either transport. */
export function reviewFromEvent(d: Record<string, unknown>): UnifiedReview {
  return {
    editId: d.edit_id as string,
    tool: d.tool as string,
    filePath: (d.file_path as string) || "",
    diff: (d.diff as UnifiedReview["diff"]) || [],
    original: (d.original as string) || "",
    proposed: (d.proposed as string) || "",
    isNew: !!d.is_new,
    failedHunks: (d.failed_hunks as number) ?? null,
    previewImage: (d.preview_image as string) ?? null,
    caption: (d.caption as string) ?? null,
    note: (d.note as string) ?? null,
    question: (d.question as string) ?? null,
    options: (d.options as string[]) ?? null,
    files: (d.files as Record<string, string>) ?? null,
  };
}

// These add files, or ask something. No existing text changes, so there is nothing
// for Rewind to put back (restoring "" over a PNG would destroy it).
const LEAVES_TEXT_ALONE = new Set([
  "ask_user", "delete_file", "run_python", "create_table", "create_diagram", "generate_figure",
  "create_scientific_image", "latex_diff", "build_submission_zip",
]);

/**
 * What accepting a change means for this turn's Rewind point.
 * - "text": existing text changes, so Rewind can undo it.
 * - "none": nothing to undo.
 * - "reset": a rename. Rewind restores text, not file names, so going back past it
 *   would bring back references to files that no longer exist under that name.
 */
export function rewindEffect(tool: string | undefined): "text" | "none" | "reset" {
  if (tool === "rename_file") return "reset";
  return tool && LEAVES_TEXT_ALONE.has(tool) ? "none" : "text";
}

/** {path: text before the change} for every file one card touches. */
export function textBefore(review: UnifiedReview): Record<string, string> {
  if (rewindEffect(review.tool) !== "text") return {};
  if (review.files && Object.keys(review.files).length) return review.files;
  return review.filePath ? { [review.filePath]: review.original } : {};
}

const TITLES: Record<string, string> = {
  create_diagram: "AI drew a diagram (TikZ — it compiles)",
  generate_figure: "AI generated an image",
  create_scientific_image: "AI illustrated your paper",
  run_python: "AI ran a Python script",
  create_table: "AI built a table",
  rename_file: "AI wants to rename a file",
  delete_file: "AI wants to delete a file",
  rename_symbol: "AI wants to rename a symbol",
  restore_version: "AI wants to restore an earlier version",
  latex_diff: "AI made a marked-up PDF",
  switch_template: "AI converted the template",
  build_submission_zip: "AI packaged your submission",
};

export function reviewTitle(review: UnifiedReview): string {
  return TITLES[review.tool] ?? `AI proposes ${review.isNew ? "a new file" : "an edit"}`;
}

import { useEditorStore } from "@/store/editorStore";
import { activeWebSocket } from "@/hooks/useWebSocket";

/**
 * Kick off a Mode 1 (on-demand) paraphrase: stash the in-flight state so
 * ParaphraseReviewBanner renders, then send the request over the existing WebSocket.
 *
 * `range` is the source span (absolute CodeMirror offsets) to replace on Accept, or
 * null when the PDF→source mapping was low-confidence (the card then offers copy-only).
 */
export function startParaphrase(opts: {
  text: string;
  context?: string | null;
  range: { from: number; to: number } | null;
}): void {
  const ws = activeWebSocket.current;
  if (!ws || ws.readyState !== WebSocket.OPEN) return;
  const { selectedModel, paraphraserParams, setParaphrase } = useEditorStore.getState();

  const requestId =
    typeof crypto !== "undefined" && crypto.randomUUID ? crypto.randomUUID() : String(Date.now());

  setParaphrase({
    requestId,
    status: "streaming",
    originalText: opts.text,
    result: "",
    range: opts.range,
  });

  ws.send(
    JSON.stringify({
      type: "paraphrase_request",
      request_id: requestId,
      text: opts.text,
      context: opts.context ?? null,
      params: {
        intensity: paraphraserParams.intensity,
        register: paraphraserParams.register,
        reading_level: paraphraserParams.readingLevel,
        preserve_terms: paraphraserParams.preserveTerms,
      },
      model: selectedModel,
    }),
  );
}

// Frontend feature flags.
//
// SOURCE_CONTROL_ENABLED — push-to-main / version history. Temporarily disabled:
// the feature needs S3 bucket versioning before it can ship, so the UI entry
// points (Source Control + History tabs, the draft "Push" chip, and the push
// modal) are hidden. The matching backend endpoints return 503 (see
// settings.source_control_enabled). Flip back to true once the logic is built.
export const SOURCE_CONTROL_ENABLED = false;

// CHAT_SSE — hybrid transport rollout (Phase 2). When true, writing-mode AI chat
// runs over HTTP+SSE (POST /chat/run + GET /chat/stream + POST /chat/decision|stop)
// with the agent run decoupled from the WebSocket; the WS then carries only
// collaboration/presence. When false, chat stays on the WebSocket (legacy path).
// MUST match the backend `settings.chat_sse` flag. Driven by NEXT_PUBLIC_CHAT_SSE so
// it can be toggled per-environment without a code change; defaults off (WS = rollback).
export const CHAT_SSE = process.env.NEXT_PUBLIC_CHAT_SSE === "true";

// FIGURES — Figure Studio (AI diagram/figure generation for writing mode). When
// true, the Toolbar "Generate Figure" button and the SelectionToolbar "Diagram"
// trigger render, and the backend /figures/generate endpoint is live. MUST match
// the backend `settings.figures_enabled` flag. Driven by NEXT_PUBLIC_FIGURES so it
// can be toggled per-environment; defaults off (ship dark until verified).
export const FIGURES = process.env.NEXT_PUBLIC_FIGURES === "true";

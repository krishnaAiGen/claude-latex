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

// CODE_MODE — the fourth mode: a sandboxed workspace per project, with an agent
// that reads, edits and runs the code inside it. Requires the orchestrator
// service (orchestrator/) on a Docker-capable host AND `CODE_MODE=true` on the
// backend, which otherwise 404s every /api/code route. Gated here so the tab
// never appears in an environment that cannot serve it — a visible tab leading
// to a dead page is worse than no tab.
export const CODE_MODE_ENABLED = process.env.NEXT_PUBLIC_CODE_MODE === "true";

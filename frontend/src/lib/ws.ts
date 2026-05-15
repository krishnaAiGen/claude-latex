import { getToken } from "@/lib/auth";

const WS_BASE = process.env.NEXT_PUBLIC_WS_URL || "ws://localhost:8000";

// Auth subprotocol negotiated with the backend. The JWT travels as the second
// entry in the `protocols` array (audit C4). Keeping the protocol name versioned
// makes a future migration to a different scheme trivial — change the constant
// here and on the server in lockstep.
const WS_AUTH_PROTOCOL = "scholarsk.jwt.v1";

export function createWebSocket(projectId: string): WebSocket {
  const token = getToken() || "";
  // The token used to ride in the URL query string (?token=...), which leaked
  // it into browser history, Referer headers, proxy logs, and Sentry. We now
  // send it as the second subprotocol; browsers translate this into the
  // Sec-WebSocket-Protocol header on the handshake, which is never logged.
  return new WebSocket(
    `${WS_BASE}/ws?project_id=${encodeURIComponent(projectId)}`,
    [WS_AUTH_PROTOCOL, token],
  );
}

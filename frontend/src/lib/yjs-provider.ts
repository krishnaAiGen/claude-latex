/**
 * Custom Yjs provider that piggybacks on the project's existing WebSocket.
 *
 * Rather than opening a second socket (which would mean a second JWT
 * subprotocol handshake, a second presence channel, and a second
 * reconnection loop), this provider plugs into the WS that useWebSocket
 * already owns. The WS layer just forwards binary frames and a handful of
 * collab-flavored JSON messages here.
 *
 * Wire protocol (matches backend `collab_session.py`):
 *   Binary frames are prefixed with a 1-byte tag:
 *     0x01 — sync_update      (bidirectional: a Y.Doc delta)
 *     0x02 — sync_step_2      (server → client: diff in response to step 1)
 *     0x03 — sync_step_1      (client → server: peer's state vector)
 *
 * Awareness (cursors / selections / colors) flows as JSON over the same
 * socket: `{type:"awareness_update", user_id, state}` /
 * `{type:"awareness_leave", user_id}`.
 */
import * as Y from "yjs";
import { Awareness } from "y-protocols/awareness";

// Binary frame tag ranges per collab kind. Mirrors the server-side mapping
// in backend/app/services/collab_session.py — keep these tables in sync.
//   latex    → 0x01 / 0x02 / 0x03
//   research → 0x11 / 0x12 / 0x13
export type CollabKind = "latex" | "research";

interface TagSet {
  syncUpdate: number;
  syncStep2: number;
  syncStep1: number;
}

const TAGS_BY_KIND: Record<CollabKind, TagSet> = {
  latex:    { syncUpdate: 0x01, syncStep2: 0x02, syncStep1: 0x03 },
  research: { syncUpdate: 0x11, syncStep2: 0x12, syncStep1: 0x13 },
};

/** Map an inbound binary tag back to the kind it belongs to. Returns null
 *  for unknown tags so the caller can drop the frame. */
export function kindForTag(tag: number): CollabKind | null {
  if (tag === 0x01 || tag === 0x02 || tag === 0x03) return "latex";
  if (tag === 0x11 || tag === 0x12 || tag === 0x13) return "research";
  return null;
}

// Awareness rebroadcast throttle. Matches what Figma uses; below this users
// can't perceive the lag and we cut WS traffic ~4x for chatty typists.
const AWARENESS_THROTTLE_MS = 50;

export interface ProviderOptions {
  /** Which Y.Doc this provider is bound to (latex source or research notes).
   *  Selects the binary tag range used on the wire. */
  kind: CollabKind;
  /** Returns the live WebSocket, or null if disconnected. The provider calls
   *  this on every outgoing message so reconnects pick up the new socket. */
  getSocket: () => WebSocket | null;
  /** The local user's identity. Stamped into outbound awareness so peers can
   *  render cursors with names + colors. */
  localUser: { id: string; name: string; color: string };
}

export class CollabProvider {
  readonly doc: Y.Doc;
  readonly awareness: Awareness;
  readonly kind: CollabKind;
  private readonly tags: TagSet;
  private readonly opts: ProviderOptions;
  private docUpdateHandler: (update: Uint8Array, origin: unknown) => void;
  private awarenessChangeHandler: () => void;
  private awarenessThrottleTimer: ReturnType<typeof setTimeout> | null = null;
  private pendingAwarenessSend = false;
  /** Origin tag for updates we apply from the wire. Filters our own loop. */
  private readonly REMOTE_ORIGIN = Symbol("remote");
  /** True once we've received the first sync_step_2 from the server.
   *  Consumers (the editor's Y.Text binding) MUST wait for this before
   *  calling something like `getOrCreateFileText` — otherwise they race
   *  with the inbound server state and create an orphaned Y.Text that the
   *  Y.Map's conflict resolution then leaves unreferenced (edits go to the
   *  orphan, `materialize_file_text` reads the survivor). */
  private syncedFlag = false;
  private syncedHandlers: Set<() => void> = new Set();
  get synced(): boolean { return this.syncedFlag; }
  /** Subscribe to the one-shot synced event. Returns an unsubscribe fn.
   *  If already synced when called, fires the handler synchronously so
   *  late subscribers don't deadlock. */
  onSynced(handler: () => void): () => void {
    if (this.syncedFlag) {
      handler();
      return () => {};
    }
    this.syncedHandlers.add(handler);
    return () => this.syncedHandlers.delete(handler);
  }

  constructor(doc: Y.Doc, opts: ProviderOptions) {
    this.doc = doc;
    this.awareness = new Awareness(doc);
    this.kind = opts.kind;
    this.tags = TAGS_BY_KIND[opts.kind];
    this.opts = opts;

    // Stamp local awareness with identity. Cursor/selection fields are filled
    // in by y-codemirror.next as the user moves around.
    this.awareness.setLocalStateField("user", {
      name: opts.localUser.name,
      color: opts.localUser.color,
      id: opts.localUser.id,
    });

    this.docUpdateHandler = (update, origin) => {
      // Don't echo updates we just received from the network back out.
      if (origin === this.REMOTE_ORIGIN) return;
      this.sendBinary(this.tags.syncUpdate, update);
    };
    this.doc.on("update", this.docUpdateHandler);

    this.awarenessChangeHandler = () => {
      // Throttle: ~20Hz max. Latest state always wins on the next tick.
      this.pendingAwarenessSend = true;
      if (this.awarenessThrottleTimer) return;
      this.awarenessThrottleTimer = setTimeout(() => {
        this.awarenessThrottleTimer = null;
        if (!this.pendingAwarenessSend) return;
        this.pendingAwarenessSend = false;
        this.sendAwareness();
      }, AWARENESS_THROTTLE_MS);
    };
    this.awareness.on("change", this.awarenessChangeHandler);
  }

  /** Trigger the initial sync handshake. Call on first connect AND on every
   *  reconnect — the server replies with whatever updates we're missing. */
  requestSync(): void {
    const vector = Y.encodeStateVector(this.doc);
    console.log(`[collab/${this.kind}] sync_step_1 →`, vector.byteLength, "bytes");
    this.sendBinary(this.tags.syncStep1, vector);
    // Also re-broadcast our awareness so peers reconnect see our cursor.
    this.sendAwareness();
  }

  /** Forward a binary frame received over the WS. Caller has already
   *  verified the tag belongs to this provider's kind via kindForTag. */
  handleBinaryMessage(buffer: ArrayBuffer): void {
    if (buffer.byteLength < 1) return;
    const view = new Uint8Array(buffer);
    const tag = view[0];
    const payload = view.slice(1);
    console.log(`[collab/${this.kind}] ← tag 0x` + tag.toString(16), "len", payload.byteLength);

    if (tag === this.tags.syncStep2 || tag === this.tags.syncUpdate) {
      // Apply with REMOTE_ORIGIN so we don't echo it back out via the
      // update handler above.
      Y.applyUpdate(this.doc, payload, this.REMOTE_ORIGIN);
      // First sync_step_2 — fire the synced event so deferred consumers
      // (e.g. EditorPanel's yCollab binding) can now safely look up shared
      // types like files["main.tex"] without racing the server's state.
      if (tag === this.tags.syncStep2 && !this.syncedFlag) {
        this.syncedFlag = true;
        const handlers = Array.from(this.syncedHandlers);
        this.syncedHandlers.clear();
        for (const h of handlers) {
          try { h(); } catch (e) { console.error("[collab] synced handler threw:", e); }
        }
      }
    }
    // sync_step_1 (client→server) should never arrive here.
  }

  /** Apply a peer's awareness update from the JSON channel. */
  handleAwarenessMessage(data: { type: string; user_id: string; state?: unknown }): void {
    // Never render our OWN cursor as a remote one. The server excludes the
    // sender from live awareness broadcasts, but reconnects (the join handler
    // replays peers' awareness) and multi-tab/duplicate connections can still
    // echo our own user_id back. Applied under a hashed clientId that differs
    // from our local ydoc.clientID, yCollab would draw it as a lagging "remote"
    // caret next to the real one — the cursor flicker/jump. Drop it here.
    if (data.user_id === this.opts.localUser.id) return;
    if (data.type === "awareness_update") {
      // y-protocols/awareness uses numeric "client IDs". Bridge by stamping
      // a deterministic numeric id derived from user_id, so the same user
      // across reconnects maps to the same awareness slot.
      const clientId = hashStringToInt(data.user_id);
      const states = new Map<number, unknown>();
      states.set(clientId, data.state ?? {});
      // 4th arg is `origin` — anything non-local prevents the awareness
      // change handler from re-broadcasting back to the network.
      applyAwarenessStates(this.awareness, clientId, data.state as Record<string, unknown> | null);
    } else if (data.type === "awareness_leave") {
      const clientId = hashStringToInt(data.user_id);
      applyAwarenessStates(this.awareness, clientId, null);
    }
  }

  destroy(): void {
    this.doc.off("update", this.docUpdateHandler);
    this.awareness.off("change", this.awarenessChangeHandler);
    if (this.awarenessThrottleTimer) {
      clearTimeout(this.awarenessThrottleTimer);
      this.awarenessThrottleTimer = null;
    }
    this.awareness.destroy();
  }

  // ─── Internal send helpers ────────────────────────────────────────────

  private sendBinary(tag: number, payload: Uint8Array): void {
    const ws = this.opts.getSocket();
    console.log("[collab] sendBinary tag 0x" + tag.toString(16), "ws", !!ws, "ready", ws?.readyState);
    if (!ws || ws.readyState !== WebSocket.OPEN) return;
    const frame = new Uint8Array(payload.length + 1);
    frame[0] = tag;
    frame.set(payload, 1);
    ws.send(frame);
  }

  private sendAwareness(): void {
    const ws = this.opts.getSocket();
    if (!ws || ws.readyState !== WebSocket.OPEN) return;
    const state = this.awareness.getLocalState() ?? {};
    ws.send(JSON.stringify({ type: "awareness_update", kind: this.kind, state }));
  }
}

// ─── Awareness state map helpers ────────────────────────────────────────

/** Apply a peer's state directly to the local Awareness map, bypassing the
 *  "change" event handler we registered (we don't want to ricochet remote
 *  states back onto the network). y-protocols' Awareness exposes its
 *  internal `states` Map so we can do this surgically. */
function applyAwarenessStates(
  awareness: Awareness,
  clientId: number,
  state: Record<string, unknown> | null,
): void {
  // Access the internal states Map. The official API path is
  // `applyAwarenessUpdate` but it requires the y-protocols binary format;
  // we're using JSON to keep this small and debuggable.
  const states = (awareness as unknown as { states: Map<number, unknown> }).states;
  const meta = (awareness as unknown as { meta: Map<number, { clock: number; lastUpdated: number }> }).meta;

  if (state === null) {
    if (states.has(clientId)) {
      states.delete(clientId);
      meta.delete(clientId);
      // Emit a synthetic change event so y-codemirror.next removes the cursor.
      (awareness as unknown as { emit: (k: string, args: unknown[]) => void })
        .emit("change", [{ added: [], updated: [], removed: [clientId] }, "remote"]);
    }
    return;
  }

  const existed = states.has(clientId);
  states.set(clientId, state);
  meta.set(clientId, { clock: (meta.get(clientId)?.clock ?? 0) + 1, lastUpdated: Date.now() });
  (awareness as unknown as { emit: (k: string, args: unknown[]) => void }).emit("change", [
    existed
      ? { added: [], updated: [clientId], removed: [] }
      : { added: [clientId], updated: [], removed: [] },
    "remote",
  ]);
}

/** Stable, deterministic int hash for user IDs so the same user maps to the
 *  same awareness "client ID" across reconnects. Collision risk is fine here
 *  — at most ~25 collaborators per project. */
function hashStringToInt(s: string): number {
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  // Force unsigned, clamp to JS safe int range
  return h >>> 0;
}

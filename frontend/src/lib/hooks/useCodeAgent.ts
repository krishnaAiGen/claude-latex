/**
 * The agent conversation: history, live feed, and the actions a user can take.
 *
 * What the events mean is in `lib/agentEvents`; this file is about staying
 * connected. A chat that silently stops updating looks exactly like an agent
 * that is thinking, so the feed is watched (the server speaks every couple of
 * seconds) and replaced whenever it goes quiet, ends, or fails.
 */
import { useCallback, useEffect, useRef, useState } from "react";

import {
  type AgentState,
  type ChatItem,
  EMPTY_AGENT,
  reduceAgent,
  replayAgent,
  settle,
} from "@/lib/agentEvents";
import {
  type AgentTodo,
  type SandboxStatus,
  answerQuestion,
  interrupt,
  loadHistory,
  loadTodos,
  replyPermission,
  sendMessage,
  streamAgent,
} from "@/lib/codeApi";

export type { ChatItem };

/** The server sends a snapshot every 2s; this long without one is a dead line. */
const SILENCE_LIMIT_MS = 15_000;
/** In auto mode a request this old was missed, so ask the user after all. */
const AUTO_APPROVAL_GRACE_MS = 5_000;

/** Messages just sent that the stored conversation does not contain yet. */
function unrecorded(current: ChatItem[], recorded: ChatItem[]): ChatItem[] {
  const recent = recorded.filter((i) => i.kind === "user").slice(-3);
  return current.filter((i) =>
    i.kind === "user" && i.id.startsWith("local:")
    && !recent.some((r) => r.kind === "user" && r.text === i.text));
}

interface Options {
  autonomous: boolean;
  /** The sandbox is no longer running (stopped here, elsewhere, or for idling). */
  onStopped: (status: SandboxStatus) => void;
}

export function useCodeAgent(projectId: string, enabled: boolean, { autonomous, onStopped }: Options) {
  const [state, setState] = useState<AgentState>(EMPTY_AGENT);
  const [connectionError, setConnectionError] = useState<string>();
  // Bumped to replace the stream, which is bound to one agent session.
  const [epoch, setEpoch] = useState(0);
  const sessionRef = useRef<string | null>(null);
  const seqRef = useRef<number | undefined>(undefined);
  const sendingRef = useRef(false);
  const stoppedRef = useRef(onStopped);
  useEffect(() => {
    seqRef.current = state.lastSeq;
    stoppedRef.current = onStopped;
  });

  useEffect(() => {
    if (!enabled || !projectId) return;
    let cancelled = false;
    let close: (() => void) | null = null;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let attempt = 0;
    let lastHeard = Date.now();

    const retry = () => {
      if (cancelled) return;
      close?.();
      close = null;
      clearTimeout(timer);
      const delay = Math.min(500 * 2 ** attempt, 8000);
      attempt += 1;
      // Flashing a banner on every blip trains people to ignore it.
      if (attempt > 3) setConnectionError("Connection lost. Reconnecting…");
      timer = setTimeout(subscribe, delay);
    };

    const subscribe = () => {
      if (cancelled) return;
      lastHeard = Date.now();
      close = streamAgent(
        projectId,
        (event) => {
          if (cancelled) return;
          lastHeard = Date.now();
          if (event.type === "workspace.stopped") {
            // Sending a message can restart the sandbox on purpose.
            if (!sendingRef.current) {
              stoppedRef.current((event.data?.status as SandboxStatus) ?? "stopped");
            }
            return;
          }
          if (event.type === "sandbox.error") return; // the stream ends next, and we retry
          attempt = 0;
          setConnectionError(undefined);
          setState((prev) => reduceAgent(prev, event));
        },
        { after: seqRef.current, onError: retry, onClose: retry },
      );
    };

    const wake = () => {
      if (document.visibilityState === "hidden" || Date.now() - lastHeard < 5000) return;
      attempt = 0;
      retry();
    };
    const watchdog = setInterval(() => {
      if (close && Date.now() - lastHeard > SILENCE_LIMIT_MS) retry();
    }, 3000);
    document.addEventListener("visibilitychange", wake);
    window.addEventListener("online", wake);

    // History first, then the feed from where it left off. If history can't be
    // had, the feed replays everything itself.
    void loadHistory(projectId)
      .then(({ events, sessionId }) => {
        if (cancelled) return;
        const rebuilt = replayAgent(events);
        sessionRef.current = sessionId;
        seqRef.current = rebuilt.lastSeq;
        setState((prev) => ({
          ...rebuilt,
          items: [...rebuilt.items, ...unrecorded(prev.items, rebuilt.items)],
          running: prev.running,
          sending: prev.sending,
          filesVersion: prev.filesVersion,
        }));
      })
      .catch(() => {
        if (cancelled) return;
        seqRef.current = undefined;
        setState((prev) => ({
          ...EMPTY_AGENT, running: prev.running, sending: prev.sending,
          items: unrecorded(prev.items, []),
        }));
      })
      .finally(subscribe);

    return () => {
      cancelled = true;
      clearTimeout(timer);
      clearInterval(watchdog);
      document.removeEventListener("visibilitychange", wake);
      window.removeEventListener("online", wake);
      close?.();
    };
  }, [projectId, enabled, epoch]);

  /** Send a message. Throws if it was not accepted, leaving no trace of it. */
  const send = useCallback(async (text: string, model: string) => {
    const id = `local:${crypto.randomUUID()}`;
    sendingRef.current = true;
    setState((prev) => ({
      ...prev, running: true, sending: true, idleSnapshots: 0,
      items: [...prev.items, { kind: "user", id, text, state: "sending" }],
    }));
    try {
      const { session_id } = await sendMessage(projectId, text, {
        autonomous, model, queue: state.running,
      });
      setState((prev) => ({ ...prev, sending: false, idleSnapshots: 0 }));
      if (session_id !== sessionRef.current) {
        // The agent started a new session, because this is the first message or
        // the old one went with its sandbox. Attach to it.
        sessionRef.current = session_id;
        setEpoch((e) => e + 1);
      }
    } catch (err) {
      setState((prev) => ({
        ...prev, sending: false, running: state.running,
        items: prev.items.filter((i) => i.id !== id),
      }));
      throw err;
    } finally {
      sendingRef.current = false;
    }
  }, [projectId, autonomous, state.running]);

  const stop = useCallback(async () => {
    await interrupt(projectId);
    setState((prev) => (prev.running ? { ...settle(prev, "Stopped."), endedAt: Date.now() } : prev));
  }, [projectId]);

  /** Take a request off the screen at once; put it back if the reply fails. */
  const resolve = useCallback(async (requestId: string, reply: () => Promise<void>) => {
    setState((prev) => ({
      ...prev,
      answered: [...prev.answered, requestId],
      permissions: prev.permissions.filter((p) => p.id !== requestId),
      questions: prev.questions.filter((q) => q.id !== requestId),
    }));
    try {
      await reply();
    } catch (err) {
      setState((prev) => ({ ...prev, answered: prev.answered.filter((id) => id !== requestId) }));
      throw err;
    }
  }, []);

  const answerPermission = useCallback(
    async (requestId: string, reply: "once" | "always" | "reject") => {
      const callID = state.permissions.find((p) => p.id === requestId)?.source?.callID;
      if (reply === "reject" && callID) {
        setState((prev) => ({ ...prev, declined: [...prev.declined, callID] }));
      }
      await resolve(requestId, () => replyPermission(projectId, requestId, reply));
      if (reply === "reject") {
        // Declining ends the agent's turn, and it says nothing about it.
        setState((prev) => ({
          ...settle(prev, "You declined that step, so the agent stopped. Tell it what to do instead."),
          endedAt: Date.now(),
        }));
      }
    },
    [projectId, resolve, state.permissions],
  );

  const answerAgentQuestion = useCallback(
    (requestId: string, answers: string[][] | null) =>
      resolve(requestId, () => answerQuestion(projectId, requestId, answers)),
    [projectId, resolve],
  );

  // ── plan card ───────────────────────────────────────────────────────────
  // The agent's todo list lives outside the event stream, so it is fetched
  // whenever a tool settles and when a turn ends.
  const [todos, setTodos] = useState<AgentTodo[]>([]);
  const settledTools = state.items.filter((i) => i.kind === "tool" && i.status !== "running").length;
  useEffect(() => {
    if (!enabled || !projectId) return;
    let cancelled = false;
    void loadTodos(projectId)
      .then((list) => { if (!cancelled) setTodos(list); })
      .catch(() => { /* no session yet */ });
    return () => { cancelled = true; };
  }, [projectId, enabled, settledTools, state.running]);

  // In auto mode the server answers these within moments. Showing them would
  // only flash; showing one that was missed is what un-sticks the agent.
  // The age is judged as of the latest snapshot, which re-renders every 2s.
  const [now, setNow] = useState(0);
  const hasPermissions = state.permissions.length > 0;
  useEffect(() => {
    if (!autonomous || !hasPermissions) return;
    const tick = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(tick);
  }, [autonomous, hasPermissions]);
  const permissions = autonomous
    ? state.permissions.filter((p) => now - (state.firstSeen[p.id] ?? now) > AUTO_APPROVAL_GRACE_MS)
    : state.permissions;

  return {
    items: state.items,
    permissions,
    questions: state.questions,
    running: state.running,
    waiting: state.waiting,
    contextTokens: state.contextTokens ?? null,
    filesVersion: state.filesVersion,
    settledTools,
    connectionError,
    todos,
    send,
    stop,
    answerPermission,
    answerAgentQuestion,
  };
}

"use client";

import { useEffect, useState, useRef } from "react";
import { useEditorStore } from "@/store/editorStore";
import { REVIEW_AGENTS } from "@/lib/reviewConstants";
import { getReview, cancelReview } from "@/lib/api";
import { invalidateProjectReviews, invalidateReviewProjects, invalidateReviews } from "@/lib/hooks/useApi";
import ReasoningStream from "./ReasoningStream";
import ToolTimeline from "@/components/ToolTimeline";

const WS_BASE = process.env.NEXT_PUBLIC_WS_URL || "ws://localhost:8000";

interface AgentState {
  status: "pending" | "running" | "done" | "error";
  displayProgress: number;
  sub: string;
  paper: string | null;
  findingsDone: number;
  durationMs: number | null;
}

interface LogEntry {
  t: string;   // agent id or "pipeline"
  m: string;   // message
}

interface Props {
  projectId: string;
}

export default function ReviewRunning({ projectId }: Props) {
  const { reviewConfig, reviewId, reviewProjectId, setReviewResults, setReviewPhase } = useEditorStore();
  // Use the project ID that was used to start the review (not the editor's URL project)
  const effectiveProjectId = reviewProjectId || projectId;
  const venueName = reviewConfig?.venue || "Custom venue";
  const isSpeed = reviewConfig?.mode === "speed";

  const initState = () =>
    REVIEW_AGENTS.reduce<Record<string, AgentState>>((a, g) => ({
      ...a,
      [g.id]: { status: "pending", displayProgress: 0, sub: "waiting…", paper: null, findingsDone: 0, durationMs: null },
    }), {});

  const [t, setT] = useState(0);
  const [agentState, setAgentState] = useState<Record<string, AgentState>>(initState);
  const [reasoning, setReasoning] = useState<Record<string, string>>({});
  const [metaState, setMetaState] = useState({ progress: 0, sub: "waiting for agents…" });
  const [log, setLog] = useState<LogEntry[]>([]);
  const [pipelinePct, setPipelinePct] = useState(0);
  const [benchmarkCount, setBenchmarkCount] = useState(0);
  // The three reviewers of a speed review: null until they start, [] while they write.
  const [reviewers, setReviewers] = useState<{ role: string; score: number }[] | null>(null);
  const [failed, setFailed] = useState("");
  const completedRef = useRef(false);
  const wsRef = useRef<WebSocket | null>(null);
  const streamRef = useRef<HTMLDivElement>(null);

  // Keep the newest event (now appended at the bottom) in view as the log grows.
  useEffect(() => {
    const el = streamRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [log]);


  // ── Tick: smooth animation for progress rings ───────────────────────────
  useEffect(() => {
    const iv = setInterval(() => {
      setT(x => x + 1);
      setAgentState(prev => {
        const next = { ...prev };
        REVIEW_AGENTS.forEach(a => {
          const s = { ...prev[a.id] };
          if (s.status === "running") {
            // Creep toward 85% while running (real done comes from backend)
            s.displayProgress = Math.min(85, s.displayProgress + 0.3 + Math.random() * 0.5);
          } else if (s.status === "done" || s.status === "error") {
            // Snap to 100
            s.displayProgress = Math.min(100, s.displayProgress + 8);
          }
          // pending agents stay at 0
          next[a.id] = s;
        });
        return next;
      });
    }, 220);
    return () => clearInterval(iv);
  }, []);


  // ── Open WebSocket on mount (review already started by store) ──────────
  useEffect(() => {
    if (!reviewId) {
      console.warn("[ReviewRunning] No reviewId in store — cannot open WebSocket");
      return;
    }

    const wsUrl = `${WS_BASE}/api/reviews/${reviewId}/stream`;
    console.log("[ReviewRunning] Opening WebSocket:", wsUrl);
    const ws = new WebSocket(wsUrl);
    wsRef.current = ws;

    ws.onopen = () => {
      console.log("[ReviewRunning] WebSocket CONNECTED for review", reviewId);
    };

    ws.onclose = (e) => {
      console.log("[ReviewRunning] WebSocket CLOSED, code:", e.code, "reason:", e.reason);
    };

    ws.onerror = () => {
      console.warn("[ReviewRunning] WebSocket error");
    };

    ws.onmessage = (evt) => {
      try {
        const data = JSON.parse(evt.data as string);

        if (typeof data.pct === "number") setPipelinePct(data.pct);

        switch (data.type) {
          case "pipeline":
            setLog(L => [...L, { t: "pipeline", m: data.message }]);
            break;

          case "benchmark_progress":
            setLog(L => [...L, { t: "benchmark", m: data.message }]);
            break;

          case "benchmark_paper":
            setBenchmarkCount(c => c + 1);
            setLog(L => [...L, { t: "pipeline", m: data.message }]);
            break;

          case "benchmark":
            setBenchmarkCount(data.count || 0);
            setLog(L => [...L, { t: "pipeline", m: data.message }]);
            break;

          case "agent_start":
            setAgentState(prev => ({
              ...prev,
              [data.agent]: {
                ...prev[data.agent],
                status: "running",
                sub: data.message,
              },
            }));
            setLog(L => [...L, { t: data.agent, m: data.message }]);
            break;

          case "agent_progress":
            setAgentState(prev => ({
              ...prev,
              [data.agent]: {
                ...prev[data.agent],
                sub: data.message,
              },
            }));
            setLog(L => [...L, { t: data.agent, m: `  ${data.message}` }]);
            break;

          case "agent_reasoning":
            setReasoning(prev => ({
              ...prev,
              [data.agent]: (prev[data.agent] || "") + (data.chunk || ""),
            }));
            break;

          case "agent_done": {
            const findings = data.findings || [];
            const firstBenchmark = findings.length > 0
              ? (findings[0].relatedBenchmarks?.[0] || null)
              : null;

            setAgentState(prev => ({
              ...prev,
              [data.agent]: {
                ...prev[data.agent],
                status: "done",
                displayProgress: 100,
                findingsDone: data.finding_count || findings.length,
                durationMs: data.duration_ms || null,
                sub: data.message,
                paper: firstBenchmark,
              },
            }));

            const findingLogs: LogEntry[] = findings.map((f: { severity: string; title: string }) => ({
              t: data.agent,
              m: `  [${f.severity}] ${f.title}`,
            }));
            setLog(L => [...L, ...findingLogs]);
            break;
          }

          case "agent_error":
            setAgentState(prev => ({
              ...prev,
              [data.agent]: {
                ...prev[data.agent],
                status: "error",
                sub: data.message,
              },
            }));
            setLog(L => [...L, { t: data.agent, m: data.message }]);
            break;

          case "reviewers_start":
            setReviewers([]);
            setLog(L => [...L, { t: "pipeline", m: data.message }]);
            break;

          case "reviewers_done":
            setReviewers(data.reviewers || []);
            setLog(L => [...L, { t: "pipeline", m: data.message }]);
            break;

          case "meta_start":
            setMetaState({ progress: 20, sub: data.message });
            setLog(L => [...L, { t: "pipeline", m: data.message }]);
            break;

          case "meta_done":
            setMetaState({ progress: 100, sub: data.message });
            setLog(L => [...L, { t: "pipeline", m: data.message }]);
            break;

          case "done":
            if (!completedRef.current) {
              completedRef.current = true;
              setLog(L => [...L, { t: "pipeline", m: data.message }]);
              // Read fresh from store to avoid stale closure
              const storeState = useEditorStore.getState();
              const fetchProjectId = storeState.reviewProjectId || projectId;
              console.log("[ReviewRunning] Fetching review results:", {
                fetchProjectId,
                reviewId,
                reviewProjectId: storeState.reviewProjectId,
                propProjectId: projectId,
                effectiveProjectId,
              });
              getReview(fetchProjectId, reviewId!).then(result => {
                setReviewResults(
                  result.findings,
                  result.strengths || [],
                  result.dimension_scores,
                  result.meta,
                  result.benchmarks,
                );
              }).catch(err => {
                console.error("[ReviewRunning] Failed to fetch review:", err);
              });
              // Refresh the history + dashboard lists so the just-completed
              // review shows its verdict/score without a hard refresh.
              invalidateProjectReviews(fetchProjectId);
              invalidateReviewProjects();
              invalidateReviews();
            }
            break;

          case "error":
            setLog(L => [...L, { t: "pipeline", m: `ERROR: ${data.message}` }]);
            setFailed(data.message || "The review could not be completed.");
            setAgentState(prev => Object.fromEntries(Object.entries(prev).map(([id, s]) =>
              [id, s.status === "running" ? { ...s, status: "error" as const, sub: "stopped" } : s])));
            // Refresh lists so the review's error status is reflected without a
            // hard refresh (matches the "done" handler).
            invalidateProjectReviews(useEditorStore.getState().reviewProjectId || projectId);
            invalidateReviewProjects();
            invalidateReviews();
            break;
        }
      } catch {
        // ignore parse errors
      }
    };

    return () => {
      ws.close();
    };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [reviewId]);

  const totalFindings = Object.values(agentState).reduce((a, s) => a + s.findingsDone, 0);

  return (
    <div style={{ flex: 1, display: "flex", flexDirection: "column", minHeight: 0 }}>
      {/* Header */}
      <div style={{ padding: "14px 20px", borderBottom: "1px solid var(--rule)", background: "var(--bg-2)", display: "flex", alignItems: "center", justifyContent: "space-between" }}>
        <div>
          <div style={{ fontSize: 11, color: "var(--ink-3)", fontFamily: "var(--font-mono)", letterSpacing: ".08em", textTransform: "uppercase" }}>
            reviewing against
          </div>
          <div style={{ fontSize: 15, fontWeight: 600, color: "var(--ink)", marginTop: 1 }}>
            {venueName}
            {isSpeed ? " · Speed review" : benchmarkCount > 0 ? ` · ${benchmarkCount} benchmark papers` : " · finding benchmark papers"}
          </div>
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: 14 }}>
          <div style={{ textAlign: "right" }}>
            <div style={{ fontFamily: "var(--font-mono)", fontSize: 12, color: "var(--ink-3)" }}>{totalFindings} finding{totalFindings === 1 ? "" : "s"} drafted</div>
            <div style={{ fontFamily: "var(--font-mono)", fontSize: 11, color: "var(--ink-4)" }}>{(t * 0.22).toFixed(1)}s elapsed</div>
          </div>
          <button
            className="btn sm"
            style={failed ? undefined : { background: "var(--err)", color: "white", borderColor: "var(--err)" }}
            onClick={() => {
              if (!failed && reviewId && effectiveProjectId) {
                cancelReview(effectiveProjectId, reviewId).catch(console.error);
              }
              setReviewPhase("setup");
            }}
          >
            {failed ? "Back to setup" : "■ Cancel"}
          </button>
        </div>
      </div>

      <div style={{ flex: 1, overflow: "auto", padding: "24px", display: "grid", gridTemplateColumns: "1.1fr 1fr", gap: 20, minHeight: 0 }}>
        {/* Left: agents + meta */}
        <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
          <div style={{ fontSize: 11, color: "var(--ink-3)", fontFamily: "var(--font-mono)", letterSpacing: ".08em", textTransform: "uppercase", marginBottom: 2 }}>
            {isSpeed ? "4 checks · 3 reviewers · meta-review" : "4 agents + meta · running in parallel"}
          </div>
          {failed && (
            <div role="alert" style={{
              padding: "10px 14px", borderRadius: 12, fontSize: 12.5, color: "var(--ink-2)", lineHeight: 1.5,
              background: "color-mix(in oklab, var(--err) 8%, var(--bg-2))",
              border: "1px solid color-mix(in oklab, var(--err) 30%, var(--rule))",
            }}>
              {failed}
            </div>
          )}
          {REVIEW_AGENTS.map(a => {
            const s = agentState[a.id];
            const done = s.status === "done";
            const hasError = s.status === "error";
            return (
              <div key={a.id} className="card" style={{
                padding: 14,
                borderColor: done ? a.color : hasError ? "#e53e3e" : "var(--rule)",
                background: done ? `color-mix(in oklab, ${a.color} 4%, var(--bg-2))` : "var(--bg-2)",
              }}>
                <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 8 }}>
                  {/* Circular progress ring */}
                  <div style={{ position: "relative", width: 26, height: 26, flexShrink: 0 }}>
                    <svg width="26" height="26" viewBox="0 0 26 26" style={{ transform: "rotate(-90deg)" }}>
                      <circle cx="13" cy="13" r="10" fill="none" stroke="var(--rule)" strokeWidth="2.5" />
                      <circle cx="13" cy="13" r="10" fill="none" stroke={hasError ? "#e53e3e" : a.color} strokeWidth="2.5"
                        strokeDasharray={`${(s.displayProgress / 100) * 62.8} 62.8`}
                        strokeLinecap="round"
                        style={{ transition: "stroke-dasharray .22s" }}
                      />
                    </svg>
                    {done && (
                      <span style={{ position: "absolute", inset: 0, display: "grid", placeItems: "center", fontSize: 10, color: a.color, fontWeight: 900 }}>✓</span>
                    )}
                    {hasError && (
                      <span style={{ position: "absolute", inset: 0, display: "grid", placeItems: "center", fontSize: 10, color: "#e53e3e", fontWeight: 900 }}>✗</span>
                    )}
                  </div>
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ display: "flex", alignItems: "baseline", gap: 6 }}>
                      <span style={{ fontSize: 14, fontWeight: 600, color: "var(--ink)" }}>{a.label}</span>
                      <span style={{ fontSize: 11, color: "var(--ink-4)", fontFamily: "var(--font-mono)" }}>{a.blurb}</span>
                    </div>
                    <div style={{ fontSize: 12, color: "var(--ink-3)", marginTop: 2, display: "flex", alignItems: "center", gap: 8 }}>
                      {s.status === "running" && (
                        <span style={{ display: "inline-flex", gap: 2 }}>
                          {[0, 1, 2].map(i => (
                            <span key={i} className="thinking-dot" style={{ background: a.color, width: 5, height: 5, borderRadius: "50%", animationDelay: `${i * 0.15}s` }} />
                          ))}
                        </span>
                      )}
                      <span style={{ fontFamily: "var(--font-mono)", fontSize: 11.5 }}>{s.sub}</span>
                      {s.paper && done && (
                        <span className="chip" style={{ fontSize: 10, padding: "1px 6px", borderColor: a.color, color: a.color }}>{s.paper}</span>
                      )}
                    </div>
                  </div>
                  <div style={{ fontFamily: "var(--font-mono)", fontSize: 12, color: done ? a.color : "var(--ink-3)", fontWeight: 600 }}>
                    {done
                      ? `${s.findingsDone} finding${s.findingsDone === 1 ? "" : "s"}`
                      : hasError
                      ? "failed"
                      : s.status === "running"
                      ? `${Math.round(s.displayProgress)}%`
                      : "—"}
                  </div>
                </div>
                {reasoning[a.id] && (
                  <ReasoningStream
                    text={reasoning[a.id]}
                    isRunning={s.status === "running"}
                    agentColor={a.color}
                  />
                )}
              </div>
            );
          })}

          {/* The three reviewers, who only exist in a speed review */}
          {isSpeed && (
            <div style={{ display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 10 }}>
              {["Domain expert", "Methods reviewer", "Broad reader"].map((role, i) => {
                const r = reviewers?.[i];
                return (
                  <div key={role} className="card" style={{ padding: 12, background: "var(--bg-2)", opacity: reviewers ? 1 : 0.55, transition: "opacity .25s var(--ease)" }}>
                    <div style={{ fontSize: 12.5, fontWeight: 600, color: "var(--ink)" }}>{r?.role || role}</div>
                    <div style={{ fontSize: 11, color: "var(--ink-3)", fontFamily: "var(--font-mono)", marginTop: 3 }}>
                      {r ? `${r.score.toFixed(1)}/5` : failed ? "—" : reviewers ? "writing…" : "waiting…"}
                    </div>
                  </div>
                );
              })}
            </div>
          )}

          {/* Meta-reviewer */}
          <div className="card" style={{ padding: 14, borderColor: "var(--ink-3)", background: "var(--bg-2)", marginTop: 6, borderStyle: "dashed" }}>
            <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
              <div style={{
                width: 26, height: 26, borderRadius: 8,
                background: "conic-gradient(from 200deg, var(--accent), var(--accent-2), var(--accent-3), #7C6CF6, var(--accent))",
                opacity: metaState.progress > 0 ? 1 : 0.3,
                display: "grid", placeItems: "center", color: "white", fontWeight: 700, fontSize: 11, flexShrink: 0,
              }}>Σ</div>
              <div style={{ flex: 1 }}>
                <div style={{ fontSize: 14, fontWeight: 600, color: "var(--ink)" }}>
                  Meta-reviewer{" "}
                  <span style={{ color: "var(--ink-4)", fontWeight: 400, fontSize: 11, fontFamily: "var(--font-mono)", marginLeft: 4 }}>
                    {isSpeed ? "weighs the three reviews into a decision" : "synthesizes the four into a recommendation"}
                  </span>
                </div>
                <div style={{ fontSize: 11, color: "var(--ink-3)", marginTop: 2, fontFamily: "var(--font-mono)" }}>{metaState.sub}</div>
              </div>
              <div style={{ fontFamily: "var(--font-mono)", fontSize: 12, color: metaState.progress >= 100 ? "var(--accent)" : "var(--ink-3)", fontWeight: 600 }}>
                {metaState.progress >= 100 ? "✓" : `${Math.round(metaState.progress)}%`}
              </div>
            </div>
          </div>
        </div>

        {/* Right: live timeline stream */}
        <div style={{ display: "flex", flexDirection: "column", minHeight: 0 }}>
          <div style={{ fontSize: 11, color: "var(--ink-3)", fontFamily: "var(--font-mono)", letterSpacing: ".08em", textTransform: "uppercase", marginBottom: 8 }}>
            live stream · {log.length} events
          </div>
          <div ref={streamRef} style={{ flex: 1, overflow: "auto", paddingRight: 4, paddingBottom: 20 }}>
            <ToolTimeline
              entries={log.map(e => {
                const agent = REVIEW_AGENTS.find(x => x.id === e.t);
                return {
                  label: e.t === "benchmark" ? "Search" : agent?.label ?? "Pipeline",
                  message: e.m,
                  color: e.t === "benchmark" ? "var(--accent-2)" : agent?.color ?? "var(--ink-3)",
                  isSubItem: e.m.startsWith("  "),
                };
              })}
              isRunning={!completedRef.current && !failed}
            />
          </div>
        </div>
      </div>
    </div>
  );
}

"use client";

import { Check, Circle, Loader2 } from "lucide-react";

export type AgentTodo = {
  id: number;
  task: string;
  status: "pending" | "in_progress" | "completed";
};

/**
 * The agent's plan for the current turn.
 *
 * The point is legibility, not decoration: a multi-step turn used to be a
 * spinner plus some tool chatter, so a 60-second run looked identical whether
 * it was on track or lost. A checklist that ticks over is most of why an agent
 * *feels* competent on long work — the substance is the same, the user can just
 * see it.
 *
 * Per-turn and ephemeral, matching the server: `todo.py` clears at the turn
 * boundary because a list that outlives its turn is stale advice.
 */
export default function AgentTodoList({ todos }: { todos: AgentTodo[] }) {
  if (!todos.length) return null;
  const done = todos.filter((t) => t.status === "completed").length;

  return (
    <div
      style={{
        padding: "10px 12px",
        borderRadius: 10,
        background: "var(--paper)",
        border: "1px solid var(--rule)",
      }}
    >
      <div
        style={{
          fontSize: 10.5,
          color: "var(--ink-3)",
          fontFamily: "var(--font-mono)",
          marginBottom: 7,
          display: "flex",
          alignItems: "center",
          gap: 5,
        }}
      >
        ✓ <span>plan · {done}/{todos.length} done</span>
      </div>
      <ul style={{ margin: 0, padding: 0, listStyle: "none", display: "flex", flexDirection: "column", gap: 5 }}>
        {todos.map((t) => {
          const isDone = t.status === "completed";
          const isNow = t.status === "in_progress";
          return (
            <li
              key={t.id}
              style={{
                display: "flex",
                gap: 7,
                alignItems: "flex-start",
                fontSize: 12,
                lineHeight: 1.45,
                // The active item is the one the user cares about; completed
                // work recedes rather than competing with it.
                color: isNow ? "var(--ink)" : isDone ? "var(--ink-3)" : "var(--ink-2)",
              }}
            >
              <span style={{ flexShrink: 0, marginTop: 2, display: "flex" }}>
                {isDone ? (
                  <Check size={12} style={{ color: "var(--ok, var(--accent-3))" }} />
                ) : isNow ? (
                  <Loader2 size={12} className="animate-spin" style={{ color: "var(--accent)" }} />
                ) : (
                  <Circle size={12} style={{ color: "var(--ink-3)", opacity: 0.5 }} />
                )}
              </span>
              <span style={{ textDecoration: isDone ? "line-through" : undefined }}>
                {t.task}
              </span>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

"use client";

/**
 * Bottom status strip. Everything shown here is live — sandbox state, branch,
 * cursor position, and the agent's real context usage.
 */
interface Props {
  sandboxStatus: string;
  /** Set when the project runs on the user's own computer. */
  computerName?: string;
  branch: string | null;
  changeCount: number;
  cursor: { line: number; col: number } | null;
  language: string | null;
  contextTokens: number | null;
}

function compact(n: number): string {
  return n >= 1000 ? `${Math.round(n / 1000)}k` : String(n);
}

export default function CodeStatusBar({
  sandboxStatus, computerName, branch, changeCount, cursor, language, contextTokens,
}: Props) {
  const live = sandboxStatus === "ready";
  return (
    <footer
      className="flex h-[27px] flex-none items-center gap-4 border-t px-3"
      style={{ background: "var(--c-panel)", borderColor: "var(--c-line)" }}
    >
      <span className="flex items-center gap-1.5">
        <span
          className="h-1.5 w-1.5 rounded-full"
          style={{ background: live ? "var(--c-acc)" : "var(--c-faint)" }}
        />
        <span className="c-mono text-[11.5px]" style={{ color: live ? "var(--c-acc)" : "var(--c-faint)" }}>
          {computerName ? (live ? `Running on ${computerName}` : `${computerName} is offline`) : `Sandbox ${live ? "running" : sandboxStatus}`}
        </span>
      </span>

      {branch && (
        <span className="c-mono text-[11.5px]" style={{ color: "var(--c-dim)" }}>
          {branch}{changeCount > 0 ? ` · ${changeCount} changed` : ""}
        </span>
      )}

      {language && (
        <span className="c-mono text-[11.5px]" style={{ color: "var(--c-dim)" }}>{language}</span>
      )}

      {cursor && (
        <span className="c-mono text-[11.5px]" style={{ color: "var(--c-dim)" }}>
          Ln {cursor.line}, Col {cursor.col}
        </span>
      )}

      <span className="ml-auto flex items-center gap-4">
        {contextTokens != null && contextTokens > 0 && (
          <span
            className="text-[11.5px]"
            style={{ color: "var(--c-faint)" }}
            title="How much of the conversation and code the agent is holding in mind"
          >
            {compact(contextTokens)} tokens in context
          </span>
        )}
      </span>
    </footer>
  );
}

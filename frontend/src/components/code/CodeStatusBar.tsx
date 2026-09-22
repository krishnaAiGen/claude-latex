"use client";

/**
 * Bottom status strip. Everything shown here is live — sandbox state, branch,
 * cursor position, and the agent's real context usage.
 */
interface Props {
  sandboxStatus: string;
  branch: string | null;
  changeCount: number;
  cursor: { line: number; col: number } | null;
  language: string | null;
  contextTokens: number | null;
  contextWindow: number | null;
}

function compact(n: number): string {
  return n >= 1000 ? `${Math.round(n / 1000)}k` : String(n);
}

export default function CodeStatusBar({
  sandboxStatus, branch, changeCount, cursor, language, contextTokens, contextWindow,
}: Props) {
  const live = sandboxStatus === "ready";
  return (
    <footer
      className="flex h-[27px] flex-none items-center gap-4 border-t px-3"
      style={{ background: "var(--c-panel)", borderColor: "var(--c-line)" }}
    >
      <span className="flex items-center gap-1.5">
        <span
          className={`h-1.5 w-1.5 rounded-full ${live ? "c-pulse" : ""}`}
          style={{ background: live ? "var(--c-acc)" : "var(--c-faint)" }}
        />
        <span className="c-mono text-[10.5px]" style={{ color: live ? "var(--c-acc)" : "var(--c-faint)" }}>
          sandbox {sandboxStatus}
        </span>
      </span>

      {branch && (
        <span className="c-mono text-[10.5px]" style={{ color: "var(--c-dim)" }}>
          {branch}{changeCount > 0 ? ` ±${changeCount}` : ""}
        </span>
      )}

      {language && (
        <span className="c-mono text-[10.5px]" style={{ color: "var(--c-dim)" }}>{language}</span>
      )}

      {cursor && (
        <span className="c-mono text-[10.5px]" style={{ color: "var(--c-dim)" }}>
          Ln {cursor.line}, Col {cursor.col}
        </span>
      )}

      <span className="ml-auto flex items-center gap-4">
        {contextTokens != null && contextWindow != null && contextWindow > 0 && (
          <span className="c-mono text-[10.5px]" style={{ color: "var(--c-faint)" }}>
            ctx {compact(contextTokens)} / {compact(contextWindow)}
          </span>
        )}
      </span>
    </footer>
  );
}

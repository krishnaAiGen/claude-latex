"use client";

import { useState, useMemo, useCallback, useRef } from "react";
import { Search, Plus, Check, Loader2, ExternalLink, Quote } from "lucide-react";
import { useEditorStore } from "@/store/editorStore";
import { searchExternalPapers, addPaper, type ExternalPaper } from "@/lib/api";

interface Props {
  projectId: string;
}

const PAGE_SIZE = 25;

// Normalise a title for dedup matching against the collection — the backend
// dedups on exact title, but we lower/trim/collapse-whitespace here so the
// "Added" state is robust to incidental spacing differences in the UI.
function normTitle(t: string): string {
  return t.toLowerCase().replace(/\s+/g, " ").trim();
}

type AddState = "idle" | "adding" | "added" | "error";

export default function PaperSearchPanel({ projectId }: Props) {
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<ExternalPaper[]>([]);
  const [loading, setLoading] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [searched, setSearched] = useState(false);
  const [hasMore, setHasMore] = useState(false);
  // Per-result add status, keyed by normalised title.
  const [addState, setAddState] = useState<Record<string, AddState>>({});
  // The query that produced the current results (for pagination).
  const activeQuery = useRef("");
  const offsetRef = useRef(0);

  const researchPapers = useEditorStore((s) => s.researchPapers);
  const bumpResearchPapersVersion = useEditorStore((s) => s.bumpResearchPapersVersion);

  // Titles already in the collection (from whatever the library last loaded).
  const collectionTitles = useMemo(
    () => new Set(researchPapers.map((p) => normTitle(p.title))),
    [researchPapers],
  );

  const runSearch = useCallback(async (q: string, append: boolean) => {
    const trimmed = q.trim();
    if (!trimmed) return;
    if (append) setLoadingMore(true);
    else {
      setLoading(true);
      setResults([]);
      setError(null);
      offsetRef.current = 0;
    }
    try {
      const offset = append ? offsetRef.current : 0;
      const { results: rows } = await searchExternalPapers(projectId, trimmed, {
        offset,
        limit: PAGE_SIZE,
      });
      activeQuery.current = trimmed;
      offsetRef.current = offset + rows.length;
      setHasMore(rows.length === PAGE_SIZE);
      setResults((prev) => (append ? [...prev, ...rows] : rows));
      setSearched(true);
    } catch {
      setError("Search failed. Please try again.");
    } finally {
      setLoading(false);
      setLoadingMore(false);
    }
  }, [projectId]);

  const onSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    runSearch(query, false);
  };

  const handleAdd = useCallback(async (paper: ExternalPaper) => {
    const key = normTitle(paper.title);
    setAddState((s) => ({ ...s, [key]: "adding" }));
    try {
      await addPaper(projectId, {
        title: paper.title,
        authors: paper.authors,
        year: paper.year || null,
        venue: paper.venue || null,
        abstract: paper.abstract || null,
        abstract_source: paper.abstract ? "full" : "none",
        link: paper.link || null,
        doi: paper.doi || null,
        citations: paper.citations || 0,
      });
      // Both "added" and "duplicate" mean it's now in the collection.
      setAddState((s) => ({ ...s, [key]: "added" }));
      bumpResearchPapersVersion(); // PaperLibrary re-syncs from the server.
    } catch {
      setAddState((s) => ({ ...s, [key]: "error" }));
    }
  }, [projectId, bumpResearchPapersVersion]);

  return (
    <div style={{ width: "100%", height: "100%", overflowY: "auto", background: "var(--paper)" }}>
      <div style={{ maxWidth: 760, margin: "0 auto", padding: "28px 24px 64px" }}>
        {/* Search bar */}
        <form onSubmit={onSubmit} style={{ position: "relative", marginBottom: 8 }}>
          <Search
            size={16}
            style={{ position: "absolute", left: 14, top: "50%", transform: "translateY(-50%)", color: "var(--ink-4)" }}
          />
          <input
            autoFocus
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search papers across Semantic Scholar…"
            style={{
              width: "100%", boxSizing: "border-box", height: 44,
              padding: "0 96px 0 40px", borderRadius: 10, fontSize: 14,
              border: "1px solid var(--rule)", background: "var(--bg-2)", color: "var(--ink)",
              outline: "none",
            }}
          />
          <button
            type="submit"
            disabled={loading || !query.trim()}
            className="btn"
            style={{
              position: "absolute", right: 6, top: "50%", transform: "translateY(-50%)",
              height: 32, padding: "0 14px", fontSize: 12.5, fontWeight: 600,
              opacity: loading || !query.trim() ? 0.5 : 1,
            }}
          >
            {loading ? <Loader2 size={14} className="animate-spin" /> : "Search"}
          </button>
        </form>

        <p style={{ fontSize: 11.5, color: "var(--ink-4)", margin: "0 0 20px 2px" }}>
          Find any paper and add it to this project&rsquo;s collection.
        </p>

        {/* States */}
        {loading && (
          <div style={{ display: "flex", justifyContent: "center", padding: "48px 0", color: "var(--ink-4)" }}>
            <Loader2 size={22} className="animate-spin" />
          </div>
        )}

        {error && !loading && (
          <div style={{ textAlign: "center", padding: "40px 0", color: "var(--danger, #c0392b)", fontSize: 13 }}>
            {error}
          </div>
        )}

        {!loading && !error && searched && results.length === 0 && (
          <div style={{ textAlign: "center", padding: "48px 0", color: "var(--ink-4)", fontSize: 13 }}>
            No papers found for &ldquo;{activeQuery.current}&rdquo;.
          </div>
        )}

        {/* Results */}
        {!loading && results.length > 0 && (
          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            {results.map((p, i) => {
              const key = normTitle(p.title);
              const inCollection = collectionTitles.has(key);
              const state: AddState = inCollection ? "added" : (addState[key] || "idle");
              return (
                <ResultRow
                  key={`${key}-${i}`}
                  paper={p}
                  state={state}
                  onAdd={() => handleAdd(p)}
                />
              );
            })}

            {hasMore && (
              <button
                onClick={() => runSearch(activeQuery.current, true)}
                disabled={loadingMore}
                className="btn ghost"
                style={{ alignSelf: "center", marginTop: 8, fontSize: 12.5 }}
              >
                {loadingMore ? <Loader2 size={14} className="animate-spin" /> : "Load more"}
              </button>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

function ResultRow({
  paper,
  state,
  onAdd,
}: {
  paper: ExternalPaper;
  state: AddState;
  onAdd: () => void;
}) {
  const meta = [paper.authors, paper.year ? String(paper.year) : "", paper.venue]
    .filter(Boolean)
    .join(" · ");

  return (
    <div
      style={{
        display: "flex", gap: 14, padding: "14px 16px",
        border: "1px solid var(--rule)", borderRadius: 10, background: "var(--bg-2)",
      }}
    >
      <div style={{ flex: 1, minWidth: 0 }}>
        <div style={{ display: "flex", alignItems: "baseline", gap: 8 }}>
          {paper.link ? (
            <a
              href={paper.link}
              target="_blank"
              rel="noopener noreferrer"
              style={{
                fontSize: 14, fontWeight: 600, color: "var(--ink)", lineHeight: 1.35,
                textDecoration: "none", display: "inline-flex", alignItems: "center", gap: 5,
              }}
            >
              {paper.title}
              <ExternalLink size={12} style={{ color: "var(--ink-4)", flexShrink: 0 }} />
            </a>
          ) : (
            <span style={{ fontSize: 14, fontWeight: 600, color: "var(--ink)", lineHeight: 1.35 }}>
              {paper.title}
            </span>
          )}
        </div>

        {meta && (
          <div style={{ fontSize: 12, color: "var(--ink-3)", marginTop: 4 }}>{meta}</div>
        )}

        {paper.abstract && (
          <p
            style={{
              fontSize: 12.5, color: "var(--ink-3)", lineHeight: 1.5, margin: "8px 0 0",
              display: "-webkit-box", WebkitLineClamp: 3, WebkitBoxOrient: "vertical", overflow: "hidden",
            }}
          >
            {paper.abstract}
          </p>
        )}

        {paper.citations > 0 && (
          <div style={{
            display: "inline-flex", alignItems: "center", gap: 5, marginTop: 8,
            fontSize: 11, color: "var(--ink-4)", fontFamily: "var(--font-mono)",
          }}>
            <Quote size={11} /> {paper.citations.toLocaleString()} citations
          </div>
        )}
      </div>

      {/* Add to collection */}
      <div style={{ flexShrink: 0, alignSelf: "flex-start" }}>
        {state === "added" ? (
          <span
            title="In collection"
            style={{
              display: "inline-flex", alignItems: "center", gap: 5,
              padding: "6px 12px", borderRadius: 8, fontSize: 12, fontWeight: 600,
              color: "var(--accent)", background: "color-mix(in oklab, var(--accent) 10%, transparent)",
              border: "1px solid color-mix(in oklab, var(--accent) 25%, var(--rule))",
            }}
          >
            <Check size={13} /> Added
          </span>
        ) : (
          <button
            onClick={onAdd}
            disabled={state === "adding"}
            className="btn"
            title={state === "error" ? "Retry adding to collection" : "Add to collection"}
            style={{
              display: "inline-flex", alignItems: "center", gap: 5,
              padding: "6px 12px", fontSize: 12, fontWeight: 600, whiteSpace: "nowrap",
              borderColor: state === "error" ? "var(--danger, #c0392b)" : undefined,
            }}
          >
            {state === "adding" ? (
              <Loader2 size={13} className="animate-spin" />
            ) : (
              <Plus size={13} />
            )}
            {state === "error" ? "Retry" : "Add"}
          </button>
        )}
      </div>
    </div>
  );
}

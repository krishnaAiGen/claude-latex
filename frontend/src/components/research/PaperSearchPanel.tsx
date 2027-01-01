"use client";

import { useState, useMemo, useCallback, useRef, useEffect } from "react";
import {
  Search, Check, Loader2, ChevronLeft, ChevronRight, Bookmark, Quote,
} from "lucide-react";
import { LOCAL_MODE } from "@/lib/env";
import { useEditorStore } from "@/store/editorStore";
import {
  searchExternalPapers, addPaper,
  type ExternalPaper, type ExternalSort, type ExternalSearchFilters,
} from "@/lib/api";

interface Props {
  projectId: string;
}

const PAGE_SIZE = 10;

// Semantic Scholar's standard fields-of-study list (left-sidebar facet).
const FIELDS_OF_STUDY = [
  "Computer Science", "Medicine", "Chemistry", "Biology", "Materials Science",
  "Physics", "Geology", "Psychology", "Art", "History", "Geography", "Sociology",
  "Business", "Political Science", "Economics", "Philosophy", "Mathematics",
  "Engineering", "Environmental Science", "Agricultural and Food Sciences",
  "Education", "Law", "Linguistics",
];

const SORT_OPTIONS: { value: ExternalSort; label: string }[] = [
  { value: "relevance", label: "Relevance" },
  { value: "citations", label: "Citations" },
  { value: "influential", label: "Most Influential Papers" },
  { value: "recency", label: "Recency" },
];

function normTitle(t: string): string {
  return t.toLowerCase().replace(/\s+/g, " ").trim();
}

function formatDate(p: ExternalPaper): string {
  if (p.publicationDate) {
    const d = new Date(p.publicationDate + "T00:00:00");
    if (!isNaN(d.getTime())) {
      return d.toLocaleDateString("en-US", { day: "numeric", month: "long", year: "numeric" });
    }
  }
  return p.year ? String(p.year) : "";
}

function bibtex(p: ExternalPaper): string {
  const last = p.authors[0]?.name?.split(" ").pop() || "paper";
  const key = `${last}${p.year ?? ""}`.replace(/[^A-Za-z0-9]/g, "");
  const authors = p.authors.map((a) => a.name).join(" and ");
  const lines = [
    `@article{${key},`,
    `  title={${p.title}},`,
    authors ? `  author={${authors}},` : "",
    p.year ? `  year={${p.year}},` : "",
    p.venue ? `  journal={${p.venue}},` : "",
    p.doi ? `  doi={${p.doi}},` : "",
    `}`,
  ].filter(Boolean);
  return lines.join("\n");
}

type AddState = "idle" | "adding" | "added" | "error";

export default function PaperSearchPanel({ projectId }: Props) {
  const [query, setQuery] = useState("");
  const [submittedQuery, setSubmittedQuery] = useState("");
  const [sort, setSort] = useState<ExternalSort>("relevance");

  // Filter state (live editing) + debounced signature that drives the search.
  const [filters, setFilters] = useState<ExternalSearchFilters>({
    yearMin: null, yearMax: null, hasPdf: false, fieldsOfStudy: [], venue: "", author: "",
  });
  const filtersSig = JSON.stringify(filters);
  const [appliedSig, setAppliedSig] = useState(filtersSig);
  useEffect(() => {
    const t = setTimeout(() => setAppliedSig(filtersSig), 350);
    return () => clearTimeout(t);
  }, [filtersSig]);

  const [results, setResults] = useState<ExternalPaper[]>([]);
  const [total, setTotal] = useState(0);
  const [poolCapped, setPoolCapped] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [addState, setAddState] = useState<Record<string, AddState>>({});

  // Cursor-history pagination — works for both offset (relevance) and pool cursors.
  const [history, setHistory] = useState<(string | null)[]>([null]);
  const [pageIdx, setPageIdx] = useState(0);
  const nextCursorRef = useRef<string | null>(null);

  // Latest query/sort/filters for the stable loader (avoids stale closures).
  const qRef = useRef(submittedQuery);
  const sortRef = useRef(sort);
  const filtersRef = useRef(filters);
  qRef.current = submittedQuery;
  sortRef.current = sort;
  filtersRef.current = filters;

  const researchPapers = useEditorStore((s) => s.researchPapers);
  // Manual adds land in the chat you're looking at.

  const activeConversationId = useEditorStore((s) => s.activeResearchConversationId);
  const bumpResearchPapersVersion = useEditorStore((s) => s.bumpResearchPapersVersion);
  const collectionTitles = useMemo(
    () => new Set(researchPapers.map((p) => normTitle(p.title))),
    [researchPapers],
  );

  const load = useCallback(async (cursor: string | null) => {
    const q = qRef.current.trim();
    if (!q) return;
    setLoading(true);
    setError(null);
    try {
      const resp = await searchExternalPapers(projectId, q, {
        sort: sortRef.current,
        cursor,
        pageSize: PAGE_SIZE,
        filters: filtersRef.current,
      });
      setResults(resp.results);
      setTotal(resp.total);
      setPoolCapped(resp.pool_capped);
      nextCursorRef.current = resp.next_cursor;
    } catch (e) {
      setError(LOCAL_MODE && e instanceof Error ? e.message : "Search failed. Please try again.");
      setResults([]);
      nextCursorRef.current = null;
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  // Re-run from page 1 whenever the query, sort, or (debounced) filters change.
  useEffect(() => {
    if (!submittedQuery.trim()) return;
    setHistory([null]);
    setPageIdx(0);
    load(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [submittedQuery, sort, appliedSig, load]);

  const onSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const q = query.trim();
    if (!q) return;
    if (q === submittedQuery) load(null); // same text → force refresh
    else setSubmittedQuery(q);
  };

  const goNext = () => {
    const next = nextCursorRef.current;
    if (!next) return;
    setHistory((h) => [...h.slice(0, pageIdx + 1), next]);
    setPageIdx((i) => i + 1);
    load(next);
  };
  const goPrev = () => {
    if (pageIdx === 0) return;
    const pi = pageIdx - 1;
    setPageIdx(pi);
    load(history[pi]);
  };

  const handleAdd = useCallback(async (paper: ExternalPaper) => {
    const key = normTitle(paper.title);
    setAddState((s) => ({ ...s, [key]: "adding" }));
    try {
      await addPaper(projectId, {
        conversation_id: activeConversationId,
        title: paper.title,
        authors: paper.authors.map((a) => a.name).join(", "),
        year: paper.year,
        venue: paper.venue || null,
        abstract: paper.abstract || null,
        abstract_source: paper.abstract ? "full" : "none",
        link: paper.url || null,
        // pdf_url is resolved server-side via OpenAlex on save (reliable cached
        // PDF) — the Semantic Scholar pdfUrl here is an unreliable publisher link.
        doi: paper.doi || null,
        citations: paper.citations || 0,
      });
      setAddState((s) => ({ ...s, [key]: "added" }));
      bumpResearchPapersVersion();
    } catch {
      setAddState((s) => ({ ...s, [key]: "error" }));
    }
  }, [projectId, bumpResearchPapersVersion]);

  const patchFilter = (patch: Partial<ExternalSearchFilters>) =>
    setFilters((f) => ({ ...f, ...patch }));

  const toggleField = (field: string) =>
    setFilters((f) => {
      const cur = f.fieldsOfStudy || [];
      return { ...f, fieldsOfStudy: cur.includes(field) ? cur.filter((x) => x !== field) : [...cur, field] };
    });

  const hasSearched = submittedQuery.trim().length > 0;

  return (
    <div style={{ display: "flex", width: "100%", height: "100%", overflow: "hidden", background: "var(--paper)" }}>
      {/* ── Left filter sidebar ───────────────────────────────────────── */}
      <aside style={{
        width: 232, flexShrink: 0, borderRight: "1px solid var(--rule)",
        overflowY: "auto", padding: "18px 16px", background: "var(--bg-2)",
      }}>
        <FilterGroup title="Fields of Study">
          <div style={{ display: "flex", flexDirection: "column", gap: 6, maxHeight: 220, overflowY: "auto", paddingRight: 4 }}>
            {FIELDS_OF_STUDY.map((f) => (
              <label key={f} style={chk}>
                <input
                  type="checkbox"
                  checked={(filters.fieldsOfStudy || []).includes(f)}
                  onChange={() => toggleField(f)}
                />
                {f}
              </label>
            ))}
          </div>
        </FilterGroup>

        <FilterGroup title="Date Range">
          <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
            <input
              type="number" placeholder="From" min={1900} max={2100}
              value={filters.yearMin ?? ""}
              onChange={(e) => patchFilter({ yearMin: e.target.value ? Number(e.target.value) : null })}
              style={yearInput}
            />
            <span style={{ color: "var(--ink-4)" }}>–</span>
            <input
              type="number" placeholder="To" min={1900} max={2100}
              value={filters.yearMax ?? ""}
              onChange={(e) => patchFilter({ yearMax: e.target.value ? Number(e.target.value) : null })}
              style={yearInput}
            />
          </div>
        </FilterGroup>

        <FilterGroup title="Has PDF">
          <label style={chk}>
            <input
              type="checkbox"
              checked={!!filters.hasPdf}
              onChange={(e) => patchFilter({ hasPdf: e.target.checked })}
            />
            Only papers with a PDF
          </label>
        </FilterGroup>

        <FilterGroup title="Author">
          <input
            type="text" placeholder="Author name"
            value={filters.author ?? ""}
            onChange={(e) => patchFilter({ author: e.target.value })}
            style={textInput}
          />
        </FilterGroup>

        <FilterGroup title="Journals & Conferences">
          <input
            type="text" placeholder="e.g. Nature, NeurIPS"
            value={filters.venue ?? ""}
            onChange={(e) => patchFilter({ venue: e.target.value })}
            style={textInput}
          />
        </FilterGroup>
      </aside>

      {/* ── Main column ───────────────────────────────────────────────── */}
      <div style={{ flex: 1, overflowY: "auto", minWidth: 0 }}>
        <div style={{ maxWidth: 820, margin: "0 auto", padding: "22px 24px 64px" }}>
          {/* Search bar */}
          <form onSubmit={onSubmit} style={{ position: "relative", marginBottom: 16 }}>
            <Search size={16} style={{ position: "absolute", left: 14, top: "50%", transform: "translateY(-50%)", color: "var(--ink-4)" }} />
            <input
              autoFocus value={query} onChange={(e) => setQuery(e.target.value)}
              placeholder="Search papers across Semantic Scholar…"
              style={{
                width: "100%", boxSizing: "border-box", height: 44,
                padding: "0 96px 0 40px", borderRadius: 10, fontSize: 14,
                border: "1px solid var(--rule)", background: "var(--bg-2)", color: "var(--ink)", outline: "none",
              }}
            />
            <button type="submit" disabled={loading || !query.trim()} className="btn"
              style={{
                position: "absolute", right: 6, top: "50%", transform: "translateY(-50%)",
                height: 32, padding: "0 14px", fontSize: 12.5, fontWeight: 600,
                opacity: loading || !query.trim() ? 0.5 : 1,
              }}>
              {loading ? <Loader2 size={14} className="animate-spin" /> : "Search"}
            </button>
          </form>

          {/* Results header: count + sort */}
          {hasSearched && !error && (
            <div style={{
              display: "flex", alignItems: "center", justifyContent: "space-between",
              gap: 12, marginBottom: 14, flexWrap: "wrap",
            }}>
              <span style={{ fontSize: 13, color: "var(--ink-3)" }}>
                {loading ? "Searching…" : (
                  <>About <strong style={{ color: "var(--ink)" }}>{total.toLocaleString()}</strong> results for &ldquo;{submittedQuery}&rdquo;</>
                )}
              </span>
              <label style={{ display: "inline-flex", alignItems: "center", gap: 7, fontSize: 12.5, color: "var(--ink-3)" }}>
                Sort by
                <select
                  value={sort}
                  onChange={(e) => setSort(e.target.value as ExternalSort)}
                  style={{
                    height: 30, padding: "0 8px", borderRadius: 7, fontSize: 12.5,
                    border: "1px solid var(--rule)", background: "var(--bg-2)", color: "var(--ink)", cursor: "pointer",
                  }}
                >
                  {SORT_OPTIONS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
                </select>
              </label>
            </div>
          )}

          {poolCapped && hasSearched && !loading && !error && results.length > 0 && (
            <div style={{ fontSize: 11, color: "var(--ink-4)", marginBottom: 12 }}>
              Sorting ranks the top {100} most relevant matches for this query.
            </div>
          )}

          {/* States */}
          {loading && (
            <div style={{ display: "flex", justifyContent: "center", padding: "56px 0", color: "var(--ink-4)" }}>
              <Loader2 size={22} className="animate-spin" />
            </div>
          )}
          {error && !loading && (
            <div style={{ textAlign: "center", padding: "44px 0", color: "var(--danger, #c0392b)", fontSize: 13 }}>{error}</div>
          )}
          {!loading && !error && hasSearched && results.length === 0 && (
            <div style={{ textAlign: "center", padding: "52px 0", color: "var(--ink-4)", fontSize: 13 }}>
              No papers found for &ldquo;{submittedQuery}&rdquo;.
            </div>
          )}
          {!hasSearched && !loading && (
            <div style={{ textAlign: "center", padding: "64px 0", color: "var(--ink-4)", fontSize: 13 }}>
              Search millions of papers and add them to this project&rsquo;s collection.
            </div>
          )}

          {/* Results */}
          {!loading && results.length > 0 && (
            <>
              <div style={{ display: "flex", flexDirection: "column", gap: 0 }}>
                {results.map((p, i) => {
                  const key = normTitle(p.title);
                  const state: AddState = collectionTitles.has(key) ? "added" : (addState[key] || "idle");
                  return <ResultCard key={`${p.paperId || key}-${i}`} paper={p} state={state} onAdd={() => handleAdd(p)} />;
                })}
              </div>

              {/* Pagination */}
              <div style={{ display: "flex", alignItems: "center", justifyContent: "center", gap: 14, marginTop: 24 }}>
                <button className="btn ghost" onClick={goPrev} disabled={pageIdx === 0 || loading}
                  style={{ display: "inline-flex", alignItems: "center", gap: 4, fontSize: 12.5, opacity: pageIdx === 0 ? 0.4 : 1 }}>
                  <ChevronLeft size={14} /> Prev
                </button>
                <span style={{ fontSize: 12, color: "var(--ink-4)", fontFamily: "var(--font-mono)" }}>Page {pageIdx + 1}</span>
                <button className="btn ghost" onClick={goNext} disabled={!nextCursorRef.current || loading}
                  style={{ display: "inline-flex", alignItems: "center", gap: 4, fontSize: 12.5, opacity: nextCursorRef.current ? 1 : 0.4 }}>
                  Next <ChevronRight size={14} />
                </button>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}

function FilterGroup({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div style={{ marginBottom: 20 }}>
      <h4 style={{ fontSize: 12, fontWeight: 700, color: "var(--ink)", margin: "0 0 9px", letterSpacing: 0.2 }}>{title}</h4>
      {children}
    </div>
  );
}

function ResultCard({ paper, state, onAdd }: { paper: ExternalPaper; state: AddState; onAdd: () => void }) {
  const [expanded, setExpanded] = useState(false);
  const [showCite, setShowCite] = useState(false);
  const [copied, setCopied] = useState(false);

  const authorLine = paper.authors.map((a) => a.name).join(", ");
  const date = formatDate(paper);
  const fos = (paper.fieldsOfStudy || []).join(", ");
  const summary = paper.tldr || paper.abstract;

  const copyCite = async () => {
    try {
      await navigator.clipboard.writeText(bibtex(paper));
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch { /* clipboard blocked — ignore */ }
  };

  return (
    <div style={{ padding: "18px 0", borderBottom: "1px solid var(--rule)" }}>
      <div style={{ display: "flex", gap: 16 }}>
        {/* Left: content */}
        <div style={{ flex: 1, minWidth: 0 }}>
          {paper.url ? (
            <a href={paper.url} target="_blank" rel="noopener noreferrer"
              style={{ fontSize: 16, fontWeight: 600, color: "var(--accent)", lineHeight: 1.35, textDecoration: "none" }}>
              {paper.title}
            </a>
          ) : (
            <span style={{ fontSize: 16, fontWeight: 600, color: "var(--ink)", lineHeight: 1.35 }}>{paper.title}</span>
          )}

          {authorLine && (
            <div style={{ fontSize: 12.5, color: "var(--ink-3)", marginTop: 5 }}>{authorLine}</div>
          )}

          <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: "4px 10px", marginTop: 5, fontSize: 12, color: "var(--ink-4)" }}>
            {fos && <span>{fos}</span>}
            {paper.venue && <span style={{ fontStyle: "italic" }}>{paper.venue}</span>}
            {date && <span>{date}</span>}
          </div>

          {summary && (
            <div style={{ marginTop: 10 }}>
              {paper.tldr && (
                <span style={{
                  display: "inline-block", marginRight: 7, padding: "1px 6px", borderRadius: 4,
                  fontSize: 10, fontWeight: 700, letterSpacing: 0.4, color: "var(--accent)",
                  background: "color-mix(in oklab, var(--accent) 10%, transparent)", verticalAlign: "middle",
                }}>TLDR</span>
              )}
              <span
                style={{
                  fontSize: 12.5, color: "var(--ink-3)", lineHeight: 1.55,
                  ...(expanded ? {} : { display: "-webkit-box", WebkitLineClamp: 3, WebkitBoxOrient: "vertical", overflow: "hidden" }),
                }}
              >
                {expanded && paper.abstract ? paper.abstract : summary}
              </span>
              {(paper.abstract || (summary && summary.length > 180)) && (
                <button onClick={() => setExpanded((v) => !v)}
                  style={{ display: "block", marginTop: 4, background: "none", border: "none", padding: 0, cursor: "pointer", color: "var(--accent)", fontSize: 12, fontWeight: 600 }}>
                  {expanded ? "Collapse" : "Expand"}
                </button>
              )}
            </div>
          )}

          {/* Citations + source row */}
          <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: "6px 14px", marginTop: 12 }}>
            {paper.citations > 0 && (
              <span style={{ display: "inline-flex", alignItems: "center", gap: 5, fontSize: 12, color: "var(--ink-3)", fontWeight: 600 }}>
                <Quote size={12} /> {paper.citations.toLocaleString()} citations
              </span>
            )}
            {paper.influentialCitations > 0 && (
              <span style={{ fontSize: 11.5, color: "var(--ink-4)" }}>
                {paper.influentialCitations.toLocaleString()} influential
              </span>
            )}
            {paper.hasPdf && paper.pdfUrl && (
              <a href={paper.pdfUrl} target="_blank" rel="noopener noreferrer"
                style={{ fontSize: 11.5, fontWeight: 600, color: "var(--accent)", textDecoration: "none" }}>
                [PDF]
              </a>
            )}
            {paper.source && (
              <span style={{ fontSize: 11.5, color: "var(--ink-4)" }}>{paper.source}</span>
            )}
          </div>

          {showCite && (
            <div style={{ marginTop: 10, position: "relative" }}>
              <pre style={{
                margin: 0, padding: "10px 12px", borderRadius: 8, fontSize: 11,
                background: "var(--bg-3, var(--bg-2))", border: "1px solid var(--rule)",
                color: "var(--ink-2, var(--ink))", overflowX: "auto", fontFamily: "var(--font-mono)", whiteSpace: "pre",
              }}>{bibtex(paper)}</pre>
              <button className="btn ghost" onClick={copyCite}
                style={{ position: "absolute", top: 6, right: 6, fontSize: 11, padding: "2px 8px" }}>
                {copied ? "Copied" : "Copy"}
              </button>
            </div>
          )}
        </div>

        {/* Right: actions */}
        <div style={{ flexShrink: 0, display: "flex", flexDirection: "column", gap: 8, alignItems: "stretch", width: 92 }}>
          {state === "added" ? (
            <span title="In collection" style={{
              display: "inline-flex", alignItems: "center", justifyContent: "center", gap: 5,
              padding: "6px 10px", borderRadius: 8, fontSize: 12, fontWeight: 600,
              color: "var(--accent)", background: "color-mix(in oklab, var(--accent) 10%, transparent)",
              border: "1px solid color-mix(in oklab, var(--accent) 25%, var(--rule))",
            }}>
              <Check size={13} /> Saved
            </span>
          ) : (
            <button onClick={onAdd} disabled={state === "adding"} className="btn"
              title={state === "error" ? "Retry" : "Save to collection"}
              style={{
                display: "inline-flex", alignItems: "center", justifyContent: "center", gap: 5,
                padding: "6px 10px", fontSize: 12, fontWeight: 600,
                borderColor: state === "error" ? "var(--danger, #c0392b)" : undefined,
              }}>
              {state === "adding" ? <Loader2 size={13} className="animate-spin" /> : <Bookmark size={13} />}
              {state === "error" ? "Retry" : "Save"}
            </button>
          )}
          <button onClick={() => setShowCite((v) => !v)} className="btn ghost"
            style={{ display: "inline-flex", alignItems: "center", justifyContent: "center", gap: 5, padding: "6px 10px", fontSize: 12 }}>
            <Quote size={12} /> Cite
          </button>
        </div>
      </div>
    </div>
  );
}

const chk: React.CSSProperties = {
  display: "flex", alignItems: "center", gap: 7, fontSize: 12, color: "var(--ink-2, var(--ink))", cursor: "pointer",
};
const yearInput: React.CSSProperties = {
  width: 64, height: 30, padding: "0 8px", borderRadius: 7, fontSize: 12,
  border: "1px solid var(--rule)", background: "var(--paper)", color: "var(--ink)", outline: "none",
};
const textInput: React.CSSProperties = {
  width: "100%", boxSizing: "border-box", height: 32, padding: "0 9px", borderRadius: 7, fontSize: 12,
  border: "1px solid var(--rule)", background: "var(--paper)", color: "var(--ink)", outline: "none",
};

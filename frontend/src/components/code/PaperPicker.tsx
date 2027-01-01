"use client";

/** Choose a paper for the agent to work from: from the user's own research, by
    search, by arXiv link, or a PDF from their computer. */
import { type ReactNode, useEffect, useMemo, useRef, useState } from "react";
import { BookOpen, Check, Link2, Loader2, Upload } from "lucide-react";

import { type ExternalPaper, searchExternalPapers } from "@/lib/api";
import { type CodeFile, errorText } from "@/lib/codeApi";
import {
  type AttachedPaper, type LibraryPaper, type PaperChoice, arxivIn, listLibrary, paperFromFile,
} from "@/lib/codePapers";

interface Props {
  projectId: string;
  files: CodeFile[];
  attached: AttachedPaper[];
  onToggle: (paper: AttachedPaper) => void;
  onAdd: (title: string, choice: PaperChoice | File) => void;
  onClose: () => void;
}

const same = (a: string, b: string) =>
  a.toLowerCase().replace(/[^a-z0-9]+/g, "") === b.toLowerCase().replace(/[^a-z0-9]+/g, "");

export default function PaperPicker({ projectId, files, attached, onToggle, onAdd, onClose }: Props) {
  const [query, setQuery] = useState("");
  const [mine, setMine] = useState<LibraryPaper[] | null>(null);
  const [found, setFound] = useState<{ q: string; papers: ExternalPaper[]; error?: string } | null>(null);
  const boxRef = useRef<HTMLDivElement>(null);
  const uploadRef = useRef<HTMLInputElement>(null);
  const q = query.trim();
  const arxiv = arxivIn(q);

  useEffect(() => {
    const onDown = (e: MouseEvent) => {
      const at = e.target as Element;
      if (!boxRef.current?.contains(at) && !at.closest?.("[data-paper-button]")) onClose();
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [onClose]);

  useEffect(() => {
    if (arxiv) return;
    const request = new AbortController();
    const timer = setTimeout(() => {
      listLibrary(projectId, q, request.signal)
        .then(setMine)
        .catch(() => { if (!request.signal.aborted) setMine([]); });
    }, q ? 150 : 0);
    return () => { clearTimeout(timer); request.abort(); };
  }, [projectId, q, arxiv]);

  const searchable = q.length >= 3 && !arxiv;
  useEffect(() => {
    if (!searchable) return;
    let stale = false;
    const timer = setTimeout(() => {
      searchExternalPapers(projectId, q, { pageSize: 8 })
        .then((r) => { if (!stale) setFound({ q, papers: r.results }); })
        .catch((err) => { if (!stale) setFound({ q, papers: [], error: errorText(err) }); });
    }, 500);
    return () => { stale = true; clearTimeout(timer); };
  }, [projectId, q, searchable]);

  const here = useMemo(() => files
    .map((f) => paperFromFile(f.path))
    .filter((p): p is AttachedPaper => !!p && p.title.toLowerCase().includes(q.toLowerCase())),
  [files, q]);

  const library = (mine ?? []).slice(0, q ? 12 : 30);
  const results = found?.q === q
    ? found.papers.filter((p) => !library.some((m) => same(m.title, p.title))) : [];
  const choose = (title: string, choice: PaperChoice | File) => { onAdd(title, choice); onClose(); };

  return (
    <div
      ref={boxRef}
      role="dialog"
      aria-label="Add a paper"
      onKeyDown={(e) => { if (e.key === "Escape") { e.stopPropagation(); onClose(); } }}
      className="c-pop absolute bottom-[calc(100%+8px)] left-0 z-50 flex max-h-[min(440px,60vh)] w-full flex-col p-1.5"
    >
      <div className="flex gap-1.5 pb-1.5">
        <input
          autoFocus
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter" && arxiv) choose("arXiv paper", { arxiv }); }}
          placeholder="Search papers or paste an arXiv link…"
          aria-label="Search papers or paste an arXiv link"
          className="c-field min-w-0 flex-1 rounded-lg border px-2.5 py-1.5 text-[13px]"
        />
        <button className="c-btn flex-none" onClick={() => uploadRef.current?.click()}>
          <Upload className="h-3.5 w-3.5" /> PDF
        </button>
        <input
          ref={uploadRef}
          type="file"
          accept="application/pdf,.pdf"
          className="hidden"
          onChange={(e) => {
            const file = e.target.files?.[0];
            if (file) choose(file.name.replace(/\.pdf$/i, ""), file);
          }}
        />
      </div>

      <div className="c-scroll min-h-0 flex-1 overflow-y-auto">
        {arxiv ? (
          <Row icon={<Link2 className="h-3.5 w-3.5" />} title="Add this arXiv paper" note={arxiv} onClick={() => choose("arXiv paper", { arxiv })} />
        ) : (
          <>
            {here.length > 0 && <Heading>In this project</Heading>}
            {here.map((p) => {
              const on = attached.some((a) => a.path === p.path);
              return (
                <Row
                  key={p.path} title={p.title} pressed={on}
                  icon={on ? <Check className="h-3.5 w-3.5" style={{ color: "var(--c-acc)" }} /> : undefined}
                  onClick={() => onToggle(p)}
                />
              );
            })}

            {library.length > 0 && <Heading>Your papers</Heading>}
            {library.map((p) => (
              <Row
                key={p.id} title={p.title} note={about(p.authors, p.year, p.project)}
                onClick={() => choose(p.title, { paper_id: p.id })}
              />
            ))}

            {searchable && (
              <>
                <Heading>Found online</Heading>
                {found?.q !== q && (
                  <p className="flex items-center gap-2 px-2.5 py-2 text-[12.5px]" style={{ color: "var(--c-dim)" }}>
                    <Loader2 className="h-3.5 w-3.5 animate-spin" /> Searching…
                  </p>
                )}
                {results.map((p, i) => (
                  <Row
                    key={`${p.title}-${i}`} title={p.title} note={about(namesOf(p), p.year, p.venue)}
                    onClick={() => choose(p.title, {
                      title: p.title, authors: namesOf(p), year: p.year ?? null,
                      doi: p.doi || null, link: p.url || null, pdf_url: p.pdfUrl || null,
                    })}
                  />
                ))}
                {found?.q === q && !results.length && (
                  <p className="px-2.5 py-2 text-[12.5px]" style={{ color: "var(--c-faint)" }}>
                    {found.error ? "Online search isn't answering. Paste an arXiv link instead." : "Nothing else found."}
                  </p>
                )}
              </>
            )}

            {!q && mine && !mine.length && !here.length && (
              <p className="px-2.5 py-3 text-[13px] leading-relaxed" style={{ color: "var(--c-dim)" }}>
                Papers you collect in research mode show up here. You can also search by title,
                paste an arXiv link, or upload a PDF.
              </p>
            )}
          </>
        )}
      </div>
    </div>
  );
}

const namesOf = (p: ExternalPaper) => (p.authors ?? []).map((a) => a.name).join(", ");

function about(authors?: string | null, year?: number | null, where?: string | null): string {
  const names = (authors ?? "").split(/,\s*|;\s*/).filter(Boolean);
  return [names.length > 2 ? `${names[0]} et al.` : names.join(", "), year, where].filter(Boolean).join(" · ");
}

function Heading({ children }: { children: ReactNode }) {
  return <p className="px-2.5 pb-1 pt-2 text-[12px]" style={{ color: "var(--c-faint)" }}>{children}</p>;
}

function Row({ title, note, icon, pressed, onClick }: {
  title: string; note?: string; icon?: ReactNode; pressed?: boolean; onClick: () => void;
}) {
  return (
    <button onClick={onClick} aria-pressed={pressed} title={title} className="c-item items-start gap-2.5 px-2.5 py-1.5">
      <span className="mt-[3px] flex-none" style={{ color: "var(--c-faint)" }}>{icon ?? <BookOpen className="h-3.5 w-3.5" />}</span>
      <span className="min-w-0 flex-1">
        <span className="line-clamp-2 text-[13px] leading-snug" style={{ color: "var(--c-ink)" }}>{title}</span>
        {note && <span className="mt-0.5 block truncate text-[12px]" style={{ color: "var(--c-dim)" }}>{note}</span>}
      </span>
    </button>
  );
}

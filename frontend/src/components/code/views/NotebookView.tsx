"use client";

import { useMemo, useRef, useState } from "react";

import { Code } from "./Code";
import { type ViewProps } from "./index";
import { Markdown } from "./MarkdownView";

type Text = string | string[];
interface Output {
  output_type: string;
  text?: Text;
  data?: Record<string, Text>;
  ename?: string;
  evalue?: string;
  traceback?: string[];
}
interface Cell { cell_type: string; source: Text; execution_count?: number | null; outputs?: Output[] }

const join = (text?: Text) => (Array.isArray(text) ? text.join("") : text ?? "");
const plain = (text: string) => text.replace(/\x1b\[[0-9;]*m/g, "");

/** A Jupyter notebook, with the results saved in it. */
export default function NotebookView({ content, path, readRaw }: ViewProps) {
  const book = useMemo(() => {
    try {
      const data = JSON.parse(content) as { cells?: Cell[]; metadata?: { kernelspec?: { language?: string }; language_info?: { name?: string } } };
      return { cells: data.cells ?? [], language: data.metadata?.language_info?.name ?? data.metadata?.kernelspec?.language ?? "python" };
    } catch {
      return null;
    }
  }, [content]);
  if (!book) return <p className="p-8 text-center text-[13.5px]" style={{ color: "var(--c-dim)" }}>This notebook is damaged. Choose Code to see what is in it.</p>;
  return (
    <div className="c-scroll h-full overflow-y-auto px-6 py-5">
      <div className="mx-auto max-w-[860px] space-y-4">
        {book.cells.map((cell, i) => (cell.cell_type === "markdown" ? (
          <div key={i} className="pl-12"><Markdown text={join(cell.source)} path={path} readRaw={readRaw} /></div>
        ) : (
          <div key={i}>
            <div className="flex gap-2">
              <span className="c-mono w-10 flex-none pt-3 text-right text-[11.5px]" style={{ color: "var(--c-faint)" }}>
                {cell.cell_type === "code" ? `[${cell.execution_count ?? " "}]` : ""}
              </span>
              <pre className="c-code min-w-0 flex-1"><Code text={join(cell.source)} language={cell.cell_type === "code" ? book.language : ""} /></pre>
            </div>
            <div className="space-y-2 pl-12">{cell.outputs?.map((out, n) => <Result key={n} out={out} />)}</div>
          </div>
        )))}
        {!book.cells.length && <p className="text-[13.5px]" style={{ color: "var(--c-dim)" }}>This notebook is empty.</p>}
      </div>
    </div>
  );
}

function Result({ out }: { out: Output }) {
  const data = out.data ?? {};
  for (const type of ["image/png", "image/jpeg", "image/gif", "image/svg+xml"]) {
    if (!data[type]) continue;
    const body = join(data[type]);
    const src = type === "image/svg+xml" ? `data:${type};utf8,${encodeURIComponent(body)}` : `data:${type};base64,${body.replace(/\s/g, "")}`;
    // eslint-disable-next-line @next/next/no-img-element
    return <img src={src} alt="Result" className="mt-2 max-w-full rounded-md bg-white" />;
  }
  if (data["text/html"] && !/<script/i.test(join(data["text/html"]))) return <Html html={join(data["text/html"])} />;
  if (out.output_type === "error") {
    return <pre className="c-output" style={{ color: "var(--c-red)" }}>{plain(out.traceback?.join("\n") || `${out.ename}: ${out.evalue}`)}</pre>;
  }
  const text = plain(join(out.text) || join(data["text/plain"]));
  return text ? <pre className="c-output">{text}</pre> : null;
}

/** Tables from pandas and the like. The frame can't run scripts, only be measured. */
function Html({ html }: { html: string }) {
  const ref = useRef<HTMLIFrameElement>(null);
  const [height, setHeight] = useState(60);
  const page = `<style>body{margin:0;font:13px system-ui;color:#222;background:#fff;padding:8px}table{border-collapse:collapse}td,th{padding:5px 10px;text-align:right;border-bottom:1px solid #e4e6e9}</style>${html}`;
  return (
    <iframe
      ref={ref} title="Result" srcDoc={page} sandbox="allow-same-origin"
      onLoad={() => setHeight(Math.min(600, (ref.current?.contentDocument?.documentElement.scrollHeight ?? 60) + 2))}
      className="mt-2 w-full rounded-md" style={{ height, border: 0 }}
    />
  );
}

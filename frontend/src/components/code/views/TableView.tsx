"use client";

import { useLayoutEffect, useMemo, useRef, useState } from "react";

import type { ViewProps } from "./index";
import { isNumber, parseTable } from "./table";

const ROW = 30;
const MAX_COLUMNS = 300;

/** A spreadsheet-like table. Only the rows in sight exist, so size hardly matters. */
export default function TableView({ path, content }: ViewProps) {
  const table = useMemo(() => {
    const [head = [], ...rows] = parseTable(content, /\.tsv$/i.test(path));
    const sample = rows.slice(0, 200);
    const wide = Math.max(head.length, ...sample.map((r) => r.length));
    const columns = Array.from({ length: Math.min(wide, MAX_COLUMNS) }, (_, i) => {
      const values = sample.map((r) => r[i] ?? "").filter(Boolean);
      const longest = Math.max(4, (head[i] ?? "").length + 1, ...values.map((v) => v.length));
      return { name: head[i] ?? "", number: values.length > 0 && values.every(isNumber), width: Math.min(360, longest * 7.8 + 26) };
    });
    return { rows, columns, wide };
  }, [content, path]);

  const boxRef = useRef<HTMLDivElement>(null);
  const [view, setView] = useState({ top: 0, height: 900 });
  useLayoutEffect(() => {
    const box = boxRef.current;
    if (!box) return;
    const watch = new ResizeObserver(() => setView({ top: box.scrollTop, height: box.clientHeight }));
    watch.observe(box);
    return () => watch.disconnect();
  }, []);

  const { rows, columns, wide } = table;
  const from = Math.max(0, Math.floor(view.top / ROW) - 10);
  const shown = rows.slice(from, from + Math.ceil(view.height / ROW) + 20);
  const gutter = String(rows.length).length * 7.8 + 24;
  const grid = { display: "grid", gridTemplateColumns: `${gutter}px ${columns.map((c) => `${c.width}px`).join(" ")}`, height: ROW };

  if (!columns.length) return <p className="p-8 text-center text-[13.5px]" style={{ color: "var(--c-dim)" }}>This file is empty.</p>;
  return (
    <div className="flex h-full flex-col">
      <div
        ref={boxRef}
        role="table"
        aria-rowcount={rows.length + 1}
        onScroll={(e) => setView({ top: e.currentTarget.scrollTop, height: e.currentTarget.clientHeight })}
        className="c-table c-scroll min-h-0 flex-1 overflow-auto"
      >
        <div style={{ width: "max-content", minWidth: "100%" }}>
          <div role="row" className="c-table-head" style={grid}>
            <span />
            {columns.map((c, i) => <span key={i} role="columnheader" title={c.name} data-number={c.number}>{c.name}</span>)}
          </div>
          <div style={{ height: rows.length * ROW, position: "relative" }}>
            <div style={{ position: "absolute", top: from * ROW, left: 0, right: 0 }}>
              {shown.map((row, r) => (
                <div key={from + r} role="row" className="c-table-row" style={grid}>
                  <span className="c-table-number">{from + r + 1}</span>
                  {columns.map((c, i) => <span key={i} role="cell" title={row[i]} data-number={c.number}>{row[i]}</span>)}
                </div>
              ))}
            </div>
          </div>
        </div>
      </div>
      <p className="c-view-foot">
        {rows.length.toLocaleString("en")} {rows.length === 1 ? "row" : "rows"} · {wide.toLocaleString("en")} {wide === 1 ? "column" : "columns"}
        {wide > MAX_COLUMNS && ` · showing the first ${MAX_COLUMNS}`}
      </p>
    </div>
  );
}

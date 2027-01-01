"use client";

import { useLayoutEffect, useRef, useState } from "react";
import { Loader2, Minus, Plus } from "lucide-react";
import { Document, Page, pdfjs } from "react-pdf";
import "react-pdf/dist/Page/AnnotationLayer.css";
import "react-pdf/dist/Page/TextLayer.css";

import type { ViewProps } from "./index";

pdfjs.GlobalWorkerOptions.workerSrc = "/pdf.worker.min.mjs";

const GAP = 14;
const ZOOMS = [0.5, 0.67, 0.8, 1, 1.25, 1.5, 2, 3];

export default function PdfView({ blob }: ViewProps) {
  const boxRef = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  const [zoom, setZoom] = useState(1);
  /** Height over width of each page. */
  const [pages, setPages] = useState<number[]>([]);
  const [failedFile, setFailedFile] = useState<Blob>();
  const failed = !blob || failedFile === blob;
  const [view, setView] = useState({ top: 0, height: 900 });

  useLayoutEffect(() => {
    const box = boxRef.current;
    if (!box) return;
    const measure = () => { setWidth(box.clientWidth); setView({ top: box.scrollTop, height: box.clientHeight }); };
    measure();
    const watch = new ResizeObserver(measure);
    watch.observe(box);
    return () => watch.disconnect();
  }, []);

  const pageWidth = Math.max(200, Math.min(width - 40, 900)) * zoom;
  const tops: number[] = [];
  let y = GAP;
  for (const ratio of pages) { tops.push(y); y += ratio * pageWidth + GAP; }
  const current = Math.max(1, tops.filter((t) => t <= view.top + view.height / 2).length);

  // Zooming keeps the place.
  const placeRef = useRef(0);
  useLayoutEffect(() => {
    if (boxRef.current && placeRef.current) boxRef.current.scrollTop = placeRef.current * y;
    placeRef.current = 0;
  }, [pageWidth, y]);
  const step = (by: number) => {
    placeRef.current = view.top / y;
    setZoom(ZOOMS[Math.max(0, Math.min(ZOOMS.length - 1, ZOOMS.indexOf(zoom) + by))]);
  };

  return (
    <div className="relative h-full">
      <div
        ref={boxRef}
        onScroll={(e) => setView({ top: e.currentTarget.scrollTop, height: e.currentTarget.clientHeight })}
        className="c-scroll h-full overflow-auto"
      >
        {failed ? (
          <p className="p-8 text-center text-[13.5px]" style={{ color: "var(--c-dim)" }}>This PDF is damaged or locked, so it can&apos;t be shown.</p>
        ) : (
          <Document
            file={blob}
            loading={<Loader2 className="mx-auto mt-16 h-5 w-5 animate-spin" style={{ color: "var(--c-dim)" }} />}
            error={null}
            onLoadError={() => setFailedFile(blob)}
            onLoadSuccess={async (pdf) => {
              const ratios: number[] = [];
              for (let n = 1; n <= pdf.numPages; n++) {
                const { width: w, height: h } = (await pdf.getPage(n)).getViewport({ scale: 1 });
                ratios.push(h / w);
              }
              setPages(ratios);
            }}
          >
            <div className="relative mx-auto" style={{ width: pageWidth, height: y }}>
              {pages.map((ratio, i) => {
                const near = tops[i] < view.top + view.height * 2 && tops[i] + ratio * pageWidth > view.top - view.height;
                return (
                  <div key={i} className="absolute left-0 overflow-hidden rounded-sm bg-white shadow-md" style={{ top: tops[i], width: pageWidth, height: ratio * pageWidth }}>
                    {near && <Page pageNumber={i + 1} width={pageWidth} loading={null} error={null} />}
                  </div>
                );
              })}
            </div>
          </Document>
        )}
      </div>
      {pages.length > 0 && !failed && (
        <div className="c-pop absolute bottom-3 left-1/2 flex -translate-x-1/2 items-center gap-1 px-1.5 py-1 text-[12.5px] tabular-nums">
          <span className="px-2">{current} / {pages.length}</span>
          <button className="c-icon" aria-label="Zoom out" disabled={zoom === ZOOMS[0]} onClick={() => step(-1)}><Minus className="h-3.5 w-3.5" /></button>
          <span className="w-10 text-center">{Math.round(zoom * 100)}%</span>
          <button className="c-icon" aria-label="Zoom in" disabled={zoom === ZOOMS.at(-1)} onClick={() => step(1)}><Plus className="h-3.5 w-3.5" /></button>
        </div>
      )}
    </div>
  );
}

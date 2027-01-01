"use client";

import { useLayoutEffect, useMemo, useState } from "react";

import { type ViewProps, mimeOf, viewOf } from "./index";

const kilobytes = (n: number) => (n < 1024 ** 2 ? `${Math.max(1, Math.round(n / 1024))} KB` : `${(n / 1024 ** 2).toFixed(1)} MB`);

/** A picture, sound or film. */
export default function MediaView({ path, content, blob }: ViewProps) {
  const data = useMemo(() => new Blob([blob ?? content], { type: mimeOf(path) }), [blob, content, path]);
  const [url, setUrl] = useState<string>();
  const [size, setSize] = useState<[number, number]>();
  const [actual, setActual] = useState(false);
  useLayoutEffect(() => {
    const made = URL.createObjectURL(data);
    // eslint-disable-next-line react-hooks/set-state-in-effect -- an address has to be given back, so it is made here
    setUrl(made);
    return () => URL.revokeObjectURL(made);
  }, [data]);

  const kind = viewOf(path);
  const name = path.split("/").pop();
  if (!url) return null;
  if (kind === "audio") return <div className="flex h-full items-center justify-center p-8"><audio controls src={url} className="w-full max-w-[520px]" /></div>;
  if (kind === "video") return <div className="flex h-full items-center justify-center p-4"><video controls src={url} className="max-h-full max-w-full rounded-lg" /></div>;
  return (
    <div className="flex h-full flex-col">
      <div className="c-scroll flex min-h-0 flex-1 overflow-auto p-5">
        {/* An <img>, also for SVG: scripts inside a picture don't run there. */}
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img
          src={url}
          alt={name}
          title={actual ? "Fit to the window" : "Show at full size"}
          onClick={() => setActual((v) => !v)}
          onLoad={(e) => setSize([e.currentTarget.naturalWidth, e.currentTarget.naturalHeight])}
          className={`c-checker m-auto rounded-md ${actual ? "max-w-none cursor-zoom-out" : "max-h-full max-w-full cursor-zoom-in object-contain"}`}
        />
      </div>
      <p className="c-view-foot">{[size?.[0] && `${size[0]} × ${size[1]}`, kilobytes(data.size)].filter(Boolean).join(" · ")}</p>
    </div>
  );
}

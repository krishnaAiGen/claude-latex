"use client";

import { useEffect, useRef, useState } from "react";
import { readFileAsBlobUrl } from "@/lib/api";

interface MediaViewerProps {
  projectId: string;
  filePath: string;
}

/**
 * Read-only preview for non-text project assets (images, PDFs). Bytes come
 * from the existing authenticated `/api/projects/.../files/{path}` endpoint
 * as a blob URL — that way the auth header travels with the fetch and the
 * resulting blob: URL can be dropped straight into <img>/<iframe>.
 *
 * We deliberately keep this minimal: no zoom, no edit affordances. The
 * sidebar's compile button still targets the active .tex file, so the user
 * can flip between a figure and the .tex that references it without losing
 * compile state.
 */
export default function MediaViewer({ projectId, filePath }: MediaViewerProps) {
  const [state, setState] = useState<
    | { kind: "loading" }
    | { kind: "ready"; url: string; contentType: string }
    | { kind: "error"; message: string }
  >({ kind: "loading" });
  // Track the URL we own so cleanup always revokes the right one, even if
  // the component re-renders mid-fetch (concurrent file switch).
  const ownedUrlRef = useRef<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setState({ kind: "loading" });
    readFileAsBlobUrl(projectId, filePath)
      .then(({ url, contentType }) => {
        if (cancelled) {
          // Component unmounted or path changed while we were fetching —
          // revoke immediately so the orphan blob doesn't linger.
          URL.revokeObjectURL(url);
          return;
        }
        // Revoke any previous URL we may have been holding before swapping.
        if (ownedUrlRef.current) URL.revokeObjectURL(ownedUrlRef.current);
        ownedUrlRef.current = url;
        setState({ kind: "ready", url, contentType });
      })
      .catch((err) => {
        if (cancelled) return;
        setState({ kind: "error", message: err?.message || "Failed to load file" });
      });
    return () => {
      cancelled = true;
      if (ownedUrlRef.current) {
        URL.revokeObjectURL(ownedUrlRef.current);
        ownedUrlRef.current = null;
      }
    };
  }, [projectId, filePath]);

  const ext = "." + filePath.split(".").pop()?.toLowerCase();
  const isPdf = ext === ".pdf" || (state.kind === "ready" && state.contentType === "application/pdf");
  const isImage = !isPdf && (
    [".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".bmp", ".ico"].includes(ext)
    || (state.kind === "ready" && state.contentType.startsWith("image/"))
  );

  return (
    <div className="h-full flex flex-col">
      <div
        className="flex items-center justify-between px-3 py-1 text-xs border-b"
        style={{
          backgroundColor: "var(--bg-3)",
          borderColor: "var(--rule)",
          color: "var(--ink-3)",
        }}
      >
        <span>{filePath}</span>
        <span style={{ color: "var(--ink-3)" }}>read-only preview</span>
      </div>

      <div
        className="flex-1 overflow-auto flex items-center justify-center p-4"
        style={{ backgroundColor: "var(--bg-2)" }}
      >
        {state.kind === "loading" && (
          <div style={{ color: "var(--ink-3)" }}>Loading…</div>
        )}
        {state.kind === "error" && (
          <div style={{ color: "var(--warn)" }}>Couldn&apos;t load: {state.message}</div>
        )}
        {state.kind === "ready" && isImage && (
          // eslint-disable-next-line @next/next/no-img-element
          <img
            src={state.url}
            alt={filePath}
            style={{ maxWidth: "100%", maxHeight: "100%", objectFit: "contain" }}
          />
        )}
        {state.kind === "ready" && isPdf && (
          // <embed> (not <iframe>) for PDFs: Chrome's built-in PDF viewer
          // runs in its own process and refuses to attach inside a
          // `sandbox`ed iframe over a `blob:` URL, which manifests as
          // "blocked by Chrome" with the request itself returning 200. The
          // bytes are same-origin (fetched through our authenticated API),
          // so the iframe sandbox wasn't buying real protection here.
          <embed
            src={state.url}
            type="application/pdf"
            title={filePath}
            style={{ width: "100%", height: "100%", border: "none" }}
          />
        )}
        {state.kind === "ready" && !isImage && !isPdf && (
          <div style={{ color: "var(--ink-3)" }}>
            Preview not available for this file type.
          </div>
        )}
      </div>
    </div>
  );
}

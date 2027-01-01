/**
 * How a file is shown when it is more than text.
 *
 * Each viewer is its own chunk. `loadView` fetches it before the file is shown,
 * so a file never appears half ready.
 */
import type { ComponentType } from "react";

export type ViewKind = "image" | "pdf" | "audio" | "video" | "markdown" | "table" | "notebook" | "web";

export interface ViewProps {
  path: string;
  /** The text, for formats that are text. */
  content: string;
  /** The bytes, for those that aren't. */
  blob?: Blob;
  /** Another file of the project, for pictures and styles a page refers to. */
  readRaw: (path: string) => Promise<Blob>;
}

const TYPES: Record<string, [ViewKind, string]> = {
  png: ["image", "image/png"], jpg: ["image", "image/jpeg"], jpeg: ["image", "image/jpeg"],
  gif: ["image", "image/gif"], webp: ["image", "image/webp"], bmp: ["image", "image/bmp"],
  ico: ["image", "image/x-icon"], avif: ["image", "image/avif"], svg: ["image", "image/svg+xml"],
  pdf: ["pdf", "application/pdf"],
  mp3: ["audio", "audio/mpeg"], wav: ["audio", "audio/wav"], ogg: ["audio", "audio/ogg"],
  flac: ["audio", "audio/flac"], m4a: ["audio", "audio/mp4"],
  mp4: ["video", "video/mp4"], webm: ["video", "video/webm"], mov: ["video", "video/quicktime"],
  md: ["markdown", "text/markdown"], markdown: ["markdown", "text/markdown"],
  csv: ["table", "text/csv"], tsv: ["table", "text/tab-separated-values"],
  ipynb: ["notebook", "application/json"],
  html: ["web", "text/html"], htm: ["web", "text/html"],
};

const typeOf = (path: string) => TYPES[path.split(".").pop()?.toLowerCase() ?? ""];
export const viewOf = (path: string): ViewKind | null => typeOf(path)?.[0] ?? null;
export const mimeOf = (path: string): string => typeOf(path)?.[1] ?? "application/octet-stream";
/** Not text at all, so there is no code to look at or edit. */
export const isBinary = (path: string): boolean =>
  ["image", "pdf", "audio", "video"].includes(viewOf(path) ?? "") && !/\.svg$/i.test(path);
/** A picture a program may have made. */
export const isPicture = (path: string): boolean => viewOf(path) === "image";

/** `images/a.png` or `../a.png`, as written in `docs/readme.md`. Null if it isn't in the project. */
export function besides(path: string, link: string): string | null {
  if (!link || /^([a-z][a-z0-9+.-]*:|\/\/|#)/i.test(link)) return null;
  const parts = link.startsWith("/") ? [] : path.split("/").slice(0, -1);
  let plain = link.split(/[?#]/)[0];
  try { plain = decodeURIComponent(plain); } catch { /* a stray % */ }
  for (const part of plain.split("/")) {
    if (part === "..") { if (!parts.length) return null; parts.pop(); } else if (part && part !== ".") parts.push(part);
  }
  return parts.join("/") || null;
}

const loaded = new Map<ViewKind, ComponentType<ViewProps>>();
export const loadedView = (kind: ViewKind) => loaded.get(kind);

export async function loadView(path: string): Promise<void> {
  const kind = viewOf(path);
  if (!kind || loaded.has(kind)) return;
  const view = await ({
    image: () => import("./MediaView"), audio: () => import("./MediaView"), video: () => import("./MediaView"),
    pdf: () => import("./PdfView"), markdown: () => import("./MarkdownView"), table: () => import("./TableView"),
    notebook: () => import("./NotebookView"), web: () => import("./WebView"),
  }[kind])();
  loaded.set(kind, view.default);
}

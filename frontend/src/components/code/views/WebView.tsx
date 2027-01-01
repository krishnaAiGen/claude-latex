"use client";

import { useEffect, useState } from "react";

import { type ViewProps, besides, mimeOf } from "./index";

/** Pages shown here have no storage of their own; without this, asking for it is an error. */
const STORAGE = `<script>for (const name of ["localStorage", "sessionStorage"]) {
  try { window[name]; } catch {
    const kept = new Map();
    Object.defineProperty(window, name, { value: {
      getItem: (k) => kept.has(String(k)) ? kept.get(String(k)) : null, setItem: (k, v) => void kept.set(String(k), String(v)),
      removeItem: (k) => void kept.delete(String(k)), clear: () => kept.clear(), key: (i) => [...kept.keys()][i] ?? null,
      get length() { return kept.size; } } });
  }
}</script>`;

const dataUrl = (blob: Blob) => new Promise<string>((resolve, reject) => {
  const reader = new FileReader();
  reader.onload = () => resolve(String(reader.result));
  reader.onerror = reject;
  reader.readAsDataURL(blob);
});

/** The page with the project's own styles, scripts and pictures put inside it. */
export async function bundlePage(html: string, path: string, readRaw: ViewProps["readRaw"]): Promise<string> {
  const page = new DOMParser().parseFromString(html, "text/html");
  const jobs: Promise<void>[] = [];
  const each = (selector: string, link: string, put: (el: Element, blob: Blob, from: string) => Promise<void>) => {
    for (const el of page.querySelectorAll(selector)) {
      const from = besides(path, el.getAttribute(link) ?? "");
      if (from) jobs.push(readRaw(from).then((blob) => put(el, blob, from)).catch(() => { /* left as it was */ }));
    }
  };
  each('link[rel~="stylesheet"][href]', "href", async (el, blob) => {
    const style = page.createElement("style");
    style.textContent = await blob.text();
    el.replaceWith(style);
  });
  each("script[src]", "src", async (el, blob) => {
    // As a link, not inline: inline code would ignore `defer` and run too soon.
    el.setAttribute("src", await dataUrl(new Blob([await blob.text()], { type: "text/javascript" })));
  });
  each("img[src]", "src", async (el, blob, from) => {
    el.setAttribute("src", await dataUrl(new Blob([blob], { type: mimeOf(from) })));
  });
  await Promise.all(jobs);
  page.head.insertAdjacentHTML("afterbegin", STORAGE);
  return `<!DOCTYPE html>${page.documentElement.outerHTML}`;
}

/** A web page, running on its own: it can't reach this site or the person's account. */
export default function WebView({ path, content, readRaw }: ViewProps) {
  const [page, setPage] = useState<string>();
  useEffect(() => {
    let stale = false;
    const timer = setTimeout(() => {
      void bundlePage(content, path, readRaw).then((html) => { if (!stale) setPage(html); });
    }, page === undefined ? 0 : 400);
    return () => { stale = true; clearTimeout(timer); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [content, path, readRaw]);
  if (page === undefined) return null;
  return <iframe title={path} srcDoc={page} sandbox="allow-scripts allow-forms allow-modals" className="h-full w-full bg-white" style={{ border: 0 }} />;
}

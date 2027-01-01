"use client";

import { type ReactNode, memo, useEffect, useState } from "react";
import type { LanguageSupport } from "@codemirror/language";
import { classHighlighter, highlightCode } from "@lezer/highlight";

import { loadLanguage } from "../CodeEditorPane";

const SHORT: Record<string, string> = { python: "py", python3: "py", javascript: "js", typescript: "ts", rust: "rs", markdown: "md" };

/** A piece of code, in colour once its language has loaded. */
export const Code = memo(function Code({ text, language }: { text: string; language?: string }) {
  const [colored, setColored] = useState<ReactNode[] | null>(null);
  useEffect(() => {
    let stale = false;
    const name = (language ?? "").toLowerCase();
    void loadLanguage(`x.${SHORT[name] ?? name}`).then((support) => {
      const parser = (support as LanguageSupport).language?.parser;
      if (stale) return;
      if (!parser || text.length > 100_000) { setColored(null); return; }
      const out: ReactNode[] = [];
      highlightCode(text, parser.parse(text), classHighlighter,
        (piece, classes) => out.push(classes ? <span key={out.length} className={classes}>{piece}</span> : piece),
        () => out.push("\n"));
      setColored(out);
    });
    return () => { stale = true; };
  }, [text, language]);
  return <code>{colored ?? text}</code>;
});

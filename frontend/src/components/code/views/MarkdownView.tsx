"use client";

import { type ComponentProps, isValidElement, memo, useEffect, useMemo, useState } from "react";
import ReactMarkdown from "react-markdown";
import rehypeKatex from "rehype-katex";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import "katex/dist/katex.min.css";

import { Code } from "./Code";
import { type ViewProps, besides, mimeOf } from "./index";

/** Hides the settings some Markdown files begin with. */
const withoutHeader = (text: string) => text.replace(/^---\n[\s\S]*?\n---\n/, "");

type Context = Pick<ViewProps, "path" | "readRaw">;

function Picture({ path, readRaw, src, alt, ...rest }: Context & ComponentProps<"img">) {
  const [url, setUrl] = useState<string>();
  const inside = typeof src === "string" ? besides(path, src) : null;
  useEffect(() => {
    if (!inside) return;
    let made: string | undefined;
    let gone = false;
    readRaw(inside).then((blob) => {
      if (gone) return;
      made = URL.createObjectURL(new Blob([blob], { type: mimeOf(inside) }));
      setUrl(made);
    }).catch(() => { /* the alt text stays */ });
    return () => { gone = true; if (made) URL.revokeObjectURL(made); };
  }, [inside, readRaw]);
  // eslint-disable-next-line @next/next/no-img-element
  return <img {...rest} src={inside ? url : src} alt={alt ?? ""} referrerPolicy="no-referrer" />;
}

export const Markdown = memo(function Markdown({ text, path, readRaw }: Context & { text: string }) {
  const components = useMemo(() => ({
    img: ({ src, alt, title }: ComponentProps<"img">) => <Picture path={path} readRaw={readRaw} src={src} alt={alt} title={title} />,
    a: ({ href, title, children }: ComponentProps<"a">) => <a target="_blank" rel="noreferrer" href={href} title={title}>{children}</a>,
    pre: ({ children }: ComponentProps<"pre">) => {
      const code = isValidElement<{ className?: string; children?: unknown }>(children) ? children.props : null;
      return (
        <pre>
          {typeof code?.children === "string"
            ? <Code text={code.children.replace(/\n$/, "")} language={/language-(\S+)/.exec(code.className ?? "")?.[1]} />
            : children}
        </pre>
      );
    },
  }), [path, readRaw]);
  return (
    <div className="c-doc">
      <ReactMarkdown remarkPlugins={[remarkGfm, remarkMath]} rehypePlugins={[rehypeKatex]} components={components}>{text}</ReactMarkdown>
    </div>
  );
});

export default function MarkdownView({ content, path, readRaw }: ViewProps) {
  return (
    <div className="c-scroll h-full overflow-y-auto px-8 py-6">
      <div className="mx-auto max-w-[760px]">
        {content.trim() ? <Markdown text={withoutHeader(content)} path={path} readRaw={readRaw} />
          : <p className="text-[13.5px]" style={{ color: "var(--c-dim)" }}>This file is empty.</p>}
      </div>
    </div>
  );
}

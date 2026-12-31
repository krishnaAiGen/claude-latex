/**
 * Pre-process content to convert LaTeX environments to KaTeX-compatible Markdown.
 * Shared between editor ChatMessage and review ReviewChat.
 */
export function preprocessLatex(content: string): string {
  // Code is for copying. Rewriting it dropped \\label, turned \\ref into "(x)" and
  // \\cite into "[x]", so TeX pasted back from the chat no longer compiled.
  return content
    .split(/(^[ \t]*```[\s\S]*?(?:^[ \t]*```[ \t]*$|(?![\s\S]))|`[^`\n]+`)/m)
    .map((part, i) => (i % 2 ? part : convertLatex(part)))
    .join("");
}

function convertLatex(content: string): string {
  let r = content;

  // Convert LaTeX math environments to $$ blocks
  r = r.replace(
    /\\begin\{(equation|align|gather|multline)\*?\}([\s\S]*?)\\end\{\1\*?\}/g,
    (_m: string, _e: string, inner: string) => `\n$$\n${inner.trim()}\n$$\n`
  );

  // Convert \[ ... \] to $$
  r = r.replace(/\\\[([\s\S]*?)\\\]/g, (_m: string, inner: string) => `\n$$\n${inner.trim()}\n$$\n`);

  // Convert \( ... \) to inline $
  r = r.replace(/\\\(([^)]*?)\\\)/g, (_m: string, inner: string) => `$${inner.trim()}$`);

  // Convert LaTeX text commands to markdown equivalents
  r = r.replace(/\\textbf\{([^}]*)\}/g, "**$1**");
  r = r.replace(/\\textit\{([^}]*)\}/g, "*$1*");
  r = r.replace(/\\emph\{([^}]*)\}/g, "*$1*");
  r = r.replace(/\\underline\{([^}]*)\}/g, "<u>$1</u>");
  r = r.replace(/\\paragraph\{([^}]*)\}/g, "\n\n**$1**\n\n");
  r = r.replace(/\\subparagraph\{([^}]*)\}/g, "\n\n*$1*\n\n");
  r = r.replace(/\\section\*?\{([^}]*)\}/g, "\n\n## $1\n\n");
  r = r.replace(/\\subsection\*?\{([^}]*)\}/g, "\n\n### $1\n\n");
  r = r.replace(/\\subsubsection\*?\{([^}]*)\}/g, "\n\n#### $1\n\n");

  // Convert \cite{...} to readable format
  r = r.replace(/\\cite[pt]?\{([^}]*)\}/g, "[$1]");

  // Convert \label{...} and \ref{...}
  r = r.replace(/\\label\{([^}]*)\}/g, "");
  r = r.replace(/\\(?:eq)?ref\{([^}]*)\}/g, "($1)");

  // Convert itemize/enumerate to markdown lists
  r = r.replace(/\\begin\{itemize\}/g, "");
  r = r.replace(/\\end\{itemize\}/g, "");
  r = r.replace(/\\begin\{enumerate\}/g, "");
  r = r.replace(/\\end\{enumerate\}/g, "");
  r = r.replace(/\\item\s*/g, "- ");

  // Clean up remaining LaTeX commands
  r = r.replace(/\\qed/g, "\\square");
  r = r.replace(/\\quad/g, "  ");
  r = r.replace(/\\qquad/g, "    ");
  r = r.replace(/\\noindent\s*/g, "");
  r = r.replace(/\\hfill/g, "");
  r = r.replace(/\\\\(?!\n)/g, "\n");

  // Clean up excessive newlines
  r = r.replace(/\n{4,}/g, "\n\n\n");

  return r;
}

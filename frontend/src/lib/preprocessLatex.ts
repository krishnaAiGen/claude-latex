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

// $$...$$, or $...$ as a person means it: no space inside the dollars, and no digit after
// the closing one. So "from $10 to $11" is money.
const MATH = /(\$\$[\s\S]*?\$\$|(?<![\\$])\$(?![\s$])(?:\\[\s\S]|[^$\\])*?(?<!\s)\$(?![\d$]))/;

function displayMath(inner: string): string {
  const body = inner.replace(/\\label\{[^}]*\}/g, "").trim();
  // KaTeX takes line breaks and alignment only inside an environment.
  const bare = body.replace(/\\begin\{(\w+\*?)\}[\s\S]*?\\end\{\1\}/g, "");
  return `\n$$\n${/\\\\|(?<!\\)&/.test(bare) ? `\\begin{aligned}\n${body}\n\\end{aligned}` : body}\n$$\n`;
}

function convertLatex(content: string): string {
  return content
    .replace(
      /\\begin\{(equation|align|gather|multline|eqnarray)(\*?)\}([\s\S]*?)\\end\{\1\2\}/g,
      (_m: string, _e: string, _s: string, inner: string) => displayMath(inner)
    )
    .replace(/\\\[([\s\S]*?)\\\]/g, (_m: string, inner: string) => displayMath(inner))
    .replace(/\\\(([\s\S]*?)\\\)/g, (_m: string, inner: string) => `$${inner.trim()}$`)
    .split(MATH)
    // Text commands mean something else inside a formula: "\\" ends a matrix row.
    .map((part, i) => (i % 2 ? part : convertText(part)))
    .join("")
    .replace(/\n{4,}/g, "\n\n\n");
}

function convertText(content: string): string {
  // A dollar that opened no formula.
  let r = content.replace(/(?<!\\)\$/g, "\\$");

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
  r = r.replace(/\\qed\b/g, "∎");
  r = r.replace(/\\q?quad\b/g, "  ");
  r = r.replace(/\\noindent\s*/g, "");
  r = r.replace(/\\hfill/g, "");
  r = r.replace(/\\\\(?!\n)/g, "\n");

  return r;
}

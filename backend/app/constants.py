DEFAULT_LATEX = r"""\documentclass{article}
\usepackage[utf8]{inputenc}
\usepackage{amsmath}
\usepackage{graphicx}

\title{My Document}
\author{Author Name}
\date{\today}

\begin{document}

\maketitle

\section{Introduction}
Write your introduction here.

\section{Main Content}
Add your main content here.

\section{Conclusion}
Write your conclusion here.

\end{document}
"""

# ── Beamer deck seed (kind="ppt") ────────────────────────────────────────────
# Everything here is stock beamer + stock TeX Live, so it compiles under the same
# `latexmk -pdf` (pdflatex) run as a paper with no engine flag and no extra files
# seeded alongside — the Madrid theme and `example-image` (from the `mwe` package)
# both ship with the texlive/texlive:latest image the compiler runs in.
#
# The frames are not decoration: they are the patterns the editor agent imitates
# when asked to add a slide. Hence one of each shape worth copying — overlay
# bullets, a captioned figure, a two-column split, and a block — plus \section
# grouping so \tableofcontents and the outline panel have something to show.
#
# __TITLE__ / __AUTHOR__ are substituted by build_beamer_seed(). Markers rather
# than str.format placeholders because the body is dense with LaTeX braces.
DEFAULT_BEAMER = r"""\documentclass[11pt]{beamer}
\usetheme{Madrid}

\usepackage[utf8]{inputenc}
\usepackage{amsmath}
\usepackage{graphicx}

\title{__TITLE__}
\subtitle{A short subtitle}
\author{__AUTHOR__}
\institute{Institution}
\date{\today}

\begin{document}

\frame{\titlepage}

\begin{frame}
\frametitle{Outline}
\tableofcontents
\end{frame}

\section{Introduction}

\begin{frame}
\frametitle{Motivation}
Set up the problem in one or two sentences.
\begin{itemize}
  \item<1-> First point
  \item<2-> Second point, revealed on the next slide
  \item<3-> Third point
\end{itemize}
\end{frame}

\section{Results}

\begin{frame}
\frametitle{A Figure}
\begin{figure}
  \centering
  \includegraphics[width=0.6\textwidth]{example-image}
  \caption{Caption describing the figure.}
\end{figure}
\end{frame}

\begin{frame}
\frametitle{Two Columns}
\begin{columns}
\column{0.5\textwidth}
Left column text.
\[ E = mc^2 \]
\column{0.5\textwidth}
Right column text.
\end{columns}
\end{frame}

\section{Conclusion}

\begin{frame}
\frametitle{Takeaways}
\begin{block}{Main result}
State the key finding here.
\end{block}
Use \alert{alert} sparingly for emphasis.
\end{frame}

\end{document}
"""

# Order matters: the backslash must be replaced first, or it would re-escape the
# backslashes introduced by the later rules.
_LATEX_ESCAPES = [
    ("\\", r"\textbackslash{}"),
    ("&", r"\&"),
    ("%", r"\%"),
    ("$", r"\$"),
    ("#", r"\#"),
    ("_", r"\_"),
    ("{", r"\{"),
    ("}", r"\}"),
    ("~", r"\textasciitilde{}"),
    ("^", r"\textasciicircum{}"),
]


def escape_latex(text: str) -> str:
    """Make user-supplied text safe to drop into a .tex file.

    Project names and display names are free-form, so a title like
    "R&D: 100% _done_" would otherwise take the very first compile down with
    a "Misplaced alignment tab" or a runaway argument.
    """
    for raw, escaped in _LATEX_ESCAPES:
        text = text.replace(raw, escaped)
    return text


def build_beamer_seed(title: str | None = None, author: str | None = None) -> str:
    """DEFAULT_BEAMER with the project name and the creator's name filled in, so
    the first compile shows the user's own deck rather than a stock placeholder."""
    clean_title = escape_latex((title or "").strip()) or "Presentation Title"
    clean_author = escape_latex((author or "").strip()) or "Author Name"
    return DEFAULT_BEAMER.replace("__TITLE__", clean_title).replace("__AUTHOR__", clean_author)

"""S0.1 — the cross-reference map reaches the editing loop.

`build_reference_map` has always run every turn (analyze_latex), but its only
consumer was the parse_instruction classifier, so the editing agent was asked to
fix citations while blind to the reference graph. These tests pin the compact
report's content and the fact that it lands in the agent's prompt.
"""
import unittest

from app.agent.nodes.analyze_latex import analyze_latex
from app.agent.nodes.editor_agent import _build_human_message
from app.utils.latex_parser import parse_latex
from app.utils.reference_map import (
    build_reference_map,
    cite_keys,
    dangling_refs,
    reference_health,
    unreferenced_labels,
)

DOC = r"""\documentclass{article}
\begin{document}
\section{Intro}
\label{sec:intro}
Transformers \cite{vaswani2017} and BERT \cite{devlin2019, brown2020} matter.
See Figure~\ref{fig:missing} and Section~\ref{sec:intro}.
\section{Method}
\label{sec:method}
\end{document}
"""


def _refs(content: str = DOC):
    structure = parse_latex(content)
    sections = [
        {"title": s.title, "start_line": s.start_line, "end_line": s.end_line}
        for s in structure.sections
    ]
    return build_reference_map(content, sections)


class TestReferenceMapAccessors(unittest.TestCase):
    def test_cite_keys_extracted_including_multi_key_braces(self):
        # \cite{devlin2019, brown2020} is two keys, not one.
        self.assertEqual(
            sorted(cite_keys(_refs())),
            ["brown2020", "devlin2019", "vaswani2017"],
        )

    def test_dangling_ref_detected_with_line(self):
        dangling = dangling_refs(_refs())
        self.assertEqual([lbl for lbl, _ in dangling], ["fig:missing"])
        self.assertEqual(dangling[0][1], 6)

    def test_defined_and_referenced_label_is_not_dangling(self):
        self.assertNotIn("sec:intro", [lbl for lbl, _ in dangling_refs(_refs())])

    def test_unreferenced_label_reported(self):
        self.assertEqual(unreferenced_labels(_refs()), ["sec:method"])

    def test_cite_keys_never_leak_into_label_checks(self):
        refs = _refs()
        self.assertFalse(any(l.startswith("cite:") for l, _ in dangling_refs(refs)))
        self.assertFalse(any(l.startswith("cite:") for l in unreferenced_labels(refs)))


class TestReferenceHealthFormat(unittest.TestCase):
    def test_report_names_keys_broken_refs_and_unused_labels(self):
        out = reference_health(_refs())
        self.assertIn("vaswani2017", out)
        self.assertIn("BROKEN", out)
        self.assertIn("fig:missing (line 6)", out)
        self.assertIn("sec:method", out)

    def test_empty_document_says_none_rather_than_erroring(self):
        out = reference_health({})
        self.assertIn("none", out.lower())

    def test_clean_document_has_no_broken_line(self):
        clean = r"""\documentclass{article}
\begin{document}
\section{Intro}\label{sec:a}
Text \cite{smith2020}. See Section~\ref{sec:a}.
\end{document}
"""
        out = reference_health(_refs(clean))
        self.assertNotIn("BROKEN", out)
        self.assertIn("smith2020", out)

    def test_long_lists_are_capped_so_a_thesis_stays_short(self):
        many = "\n".join(rf"Cite \cite{{key{i}}}" for i in range(80))
        out = reference_health(_refs(f"\\begin{{document}}\n{many}\n\\end{{document}}"))
        self.assertIn("more)", out)
        self.assertLess(len(out.splitlines()), 6)


class TestAnalyzeLatexEmitsHealth(unittest.IsolatedAsyncioTestCase):
    async def test_node_returns_ref_health(self):
        out = await analyze_latex({"latex_content": DOC})
        self.assertIn("ref_health", out)
        self.assertIn("fig:missing", out["ref_health"])
        # The verbose classifier format is still produced, unchanged.
        self.assertIn("ref_map_summary", out)


class TestHumanMessageCarriesHealth(unittest.TestCase):
    def _state(self, **over):
        base = {
            "messages": [],
            "user_instruction": "link the references",
            "skeleton": "Document class: article\nSections:\n  Intro (section, lines 3-6)",
            "ref_health": "Cross-references in main.tex:\n  \\cite keys used (1): vaswani2017",
        }
        base.update(over)
        return base

    def test_health_block_present_in_prompt(self):
        msg = _build_human_message(self._state(), "", "main.tex")
        self.assertIn("Cross-references in main.tex", msg)
        self.assertIn("vaswani2017", msg)

    def test_absent_health_is_simply_omitted(self):
        msg = _build_human_message(self._state(ref_health=None), "", "main.tex")
        self.assertNotIn("Cross-references", msg)
        self.assertIn("link the references", msg)

    def test_blank_health_is_omitted(self):
        msg = _build_human_message(self._state(ref_health="   "), "", "main.tex")
        self.assertNotIn("Cross-references", msg)


if __name__ == "__main__":
    unittest.main()

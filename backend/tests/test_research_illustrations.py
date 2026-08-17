"""Research-mode illustration plumbing.

Two things are pinned here:

1. The effort tiers. "high" (LLMCompiler) was retired because that path has no
   tool loop — a compiler run silently dropped deep_read AND generate_illustration,
   making the tier strictly weaker than the one below it. Both live tiers now run
   ReAct, so the loop's tools are always reachable.

2. `_append_unreferenced_illustrations`, the safety net for hybrid mode. In hybrid,
   Phase A drives the tools and a SECOND model writes the user-facing answer from a
   synthesis prompt that never sees tool results — so the figure markdown cannot
   survive on its own. An image the user paid for must not vanish.

Run:
    pytest backend/tests/test_research_illustrations.py
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import app.agent.nodes.research_agent as ra  # noqa: E402


# autouse fixture, NOT setup_function: pytest skips setup_function for methods
# inside a class, and every test below lives in one — so none of this ran and the
# tests were passing on state left behind by whatever executed before them.
@pytest.fixture(autouse=True)
def _run_context():
    ra._current_project_id_ctx.set("p1")
    ra._current_conversation_id_ctx.set("c1")
    ra._illustration_registry.clear()
    ra._illustration_attempts.clear()


def _register(*figs):
    ra._illustration_registry[ra._rk("p1")] = list(figs)


class TestAppendUnreferencedIllustrations:
    def test_hybrid_answer_gets_the_figure_reattached(self):
        """Phase B never saw the tool result — without this the image is lost."""
        _register({"path": "generated/a.png", "caption": "Pipeline"})
        out = ra._append_unreferenced_illustrations("p1", "Some answer text.")
        assert "![Pipeline](figure:generated/a.png)" in out
        assert out.startswith("Some answer text.")

    def test_captionless_figure_gets_a_default_alt(self):
        _register({"path": "generated/b.png", "caption": ""})
        out = ra._append_unreferenced_illustrations("p1", "Answer.")
        assert "![Illustration](figure:generated/b.png)" in out

    def test_already_placed_figures_are_not_duplicated(self):
        """The good case — the model pasted the tag inline. Leave it alone."""
        _register(
            {"path": "generated/a.png", "caption": "Pipeline"},
            {"path": "generated/b.png", "caption": "Map"},
        )
        placed = "Intro ![Pipeline](figure:generated/a.png) then ![Map](figure:generated/b.png)"
        assert ra._append_unreferenced_illustrations("p1", placed) == placed

    def test_only_the_missing_ones_are_appended(self):
        _register(
            {"path": "generated/a.png", "caption": "Pipeline"},
            {"path": "generated/b.png", "caption": "Map"},
        )
        text = "Intro ![Pipeline](figure:generated/a.png)"
        out = ra._append_unreferenced_illustrations("p1", text)
        assert out.count("figure:generated/a.png") == 1
        assert out.count("figure:generated/b.png") == 1

    def test_no_illustrations_leaves_text_untouched(self):
        _register()
        assert ra._append_unreferenced_illustrations("p1", "plain") == "plain"

    def test_empty_answer_still_surfaces_the_figure(self):
        _register({"path": "generated/a.png", "caption": "Pipeline"})
        out = ra._append_unreferenced_illustrations("p1", "")
        assert "figure:generated/a.png" in out


class TestIllustrationRegistry:
    def test_reset_clears_illustrations_for_the_run(self):
        _register({"path": "generated/a.png", "caption": "x"})
        ra._reset_citation_registry("p1")
        assert ra._illustration_map("p1") == []

    def test_map_returns_a_copy(self):
        """The map is shipped to the client; mutating it must not corrupt the run."""
        _register({"path": "generated/a.png", "caption": "x"})
        got = ra._illustration_map("p1")
        got.append({"path": "bogus"})
        assert len(ra._illustration_map("p1")) == 1


class TestEffortTiers:
    def test_only_two_tiers_are_bound_to_tools(self):
        """generate_illustration must live on the ReAct loop's toolset."""
        assert ra.generate_illustration in ra.IMAGE_TOOLS
        assert ra.generate_illustration not in ra.TOOLS  # plan-gated, bound separately

    def test_compiler_is_no_longer_selected_by_is_deep(self):
        """The compiler branch must depend ONLY on the explicit opt-in setting.

        It used to be `(is_deep or settings.research_compiler_enabled)`, which meant
        picking DeepSeek V4 Pro silently routed around every tool in the loop.
        """
        import inspect

        guard = next(
            line for line in inspect.getsource(ra.run_research_agent).splitlines()
            if line.strip().startswith("if ") and "research_compiler_enabled" in line
        )
        assert "is_deep" not in guard, f"is_deep still routes to the compiler: {guard.strip()}"

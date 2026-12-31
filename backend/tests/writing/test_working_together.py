"""The user keeps typing, says no, or changes the file while the AI is mid-edit."""
import pytest

from app.agent.tools import approval, loop_guard
from app.agent.tools import toolkit_write as w
from app.services import citation_lint
from tests.writing.harness import PROJECT, REJECT

TEXT = ("\\section{Café}\nAlpha – one.\n\nThe naïve method is slow.\n\nOmega – last.\n")
OLD, NEW = "naïve method is slow", "naïve method is fast – très"


@pytest.mark.parametrize("after,typed", [("Alpha – one.", " Déjà vu 👍."), ("Omega – last.", " Fin."), ("is slow.", " Typed next to it.")])
@pytest.mark.parametrize("tool", ["edit_file", "apply_patch"])
async def test_typing_while_the_card_is_open_is_kept(open_project, tool, after, typed):
    p = open_project({"main.tex": TEXT})
    await p.read()

    def typing(): p.browser.type("main.tex", after, typed)

    if tool == "edit_file":
        out = await p.use(approval.edit_file, meanwhile=typing, path="main.tex", old_string=OLD, new_string=NEW)
    else:
        diff = f"--- a\n+++ b\n@@ @@\n \n-The {OLD}.\n+The {NEW}.\n \n"
        out = await p.use(approval.apply_patch, meanwhile=typing, path="main.tex", udiff=diff)
    typed_only = TEXT.replace(after, after + typed)
    # Typing inside the very line being replaced may cost the AI its edit, never the user theirs.
    if after == "is slow." and tool == "apply_patch" and not out.startswith("Applied"):
        p.assert_landed(typed_only)
    else:
        p.assert_landed(typed_only.replace(OLD, NEW))


async def test_deleting_the_paragraph_during_review_does_not_bring_it_back(open_project):
    p = open_project({"main.tex": TEXT})
    await p.read()

    def delete():
        p.session.apply_text_to_file("main.tex", TEXT.replace("The naïve method is slow.\n\n", ""))

    out = await p.use(approval.edit_file, meanwhile=delete, path="main.tex", old_string=OLD, new_string=NEW)
    assert "Could not edit" in out and "naïve" not in p.text()


async def test_saying_no_changes_nothing(open_project):
    p = open_project({"main.tex": TEXT})
    await p.read()
    out = await p.use(approval.edit_file, answer=REJECT, path="main.tex", old_string=OLD, new_string=NEW)
    assert "REJECTED" in out
    p.assert_landed(TEXT)


async def test_a_file_the_user_changed_since_must_be_read_again(open_project):
    p = open_project({"main.tex": TEXT})
    await p.read()
    p.browser.type("main.tex", "Alpha", "bet")
    out = await p.edit(OLD, NEW)
    assert "FS_STALE_VERSION" in out
    await p.read()
    assert (await p.edit(OLD, NEW)).startswith("Applied")
    p.assert_landed(TEXT.replace("Alpha", "Alphabet").replace(OLD, NEW))


async def test_twenty_edits_in_a_row_need_no_second_read(open_project):
    """The loop that ran for 42 steps: each edit made the next one "stale"."""
    want = "é – \n" + "\n".join(f"Row {i:02d} – naïve & 0.{i:02d} \\\\" for i in range(20))
    p = open_project({"main.tex": want})
    await p.read()
    for i in range(20):
        old, new = f"Row {i:02d} – naïve", f"Row {i:02d} — très “bold”"
        assert (await p.edit(old, new)).startswith("Applied")
        want = want.replace(old, new)
    p.assert_landed(want)


async def test_a_rename_reaches_files_nobody_has_open(open_project):
    p = open_project("thesis", opened=("chapters/introduction.tex",), active="main.tex")
    await p.use(w.rename_symbol, kind="label", old="eq:lik", new="eq:likelihood")
    await p.use(w.rename_symbol, kind="macro", old="pop", new="popsize")
    everything = "".join(p.text(f) for f in p.paths() if f.endswith(".tex"))
    assert everything.count("eq:likelihood") == 2 and "eq:lik}" not in everything
    assert "\\pop " not in everything and "$\\pop$" not in everything and "\\newcommand{\\popsize}" in everything
    assert p.browser.text("chapters/introduction.tex") == p.text("chapters/introduction.tex")


async def test_a_number_is_not_credited_to_an_unread_paper(open_project):
    p = open_project("cs_ieee")
    await p.read()
    before = p.text()
    old, new = "Leakage inflates results~", "Leakage inflates accuracy by 30\\%~"
    assert (await p.edit(old, new)).startswith("Not applied: the figure 30 credited to kaufman2012, saeb2017")
    p.assert_landed(before)
    # The user insists that the paper says so.
    assert (await p.edit(old, new)).startswith("Applied")
    p.assert_landed(before.replace(old, new))
    # Numbers of one's own, and sentences that only move, are nobody's business.
    assert (await p.edit("We evaluate", "We gain 12\\%. We evaluate")).startswith("Applied")


async def test_a_number_from_a_paper_that_was_read_is_fine(open_project):
    p = open_project("cs_ieee")
    await p.read()
    loop_guard.note_call(PROJECT, "get_papers", {"ids": ["1"]})
    assert (await p.edit("Leakage inflates results~", "Leakage inflates accuracy by 30\\%~")).startswith("Applied")
    loop_guard.clear(PROJECT)


@pytest.mark.parametrize("amount", [r"30\%", r"30\,\%", r"$30\%$", "30 percent", "~30 percentage points", "a 30-percentage-point margin", r"$30\times$", "30-fold"])
def test_a_quantity_is_recognised_however_it_is_written(amount):
    said = citation_lint.new_cited_quantities("Old text.", f"Old text. It grows by {amount}~\\cite[12]{{a,b}}.")
    assert said == [("30", "a, b")]
    assert not citation_lint.new_cited_quantities(f"By {amount}.", f"It grows by {amount}~\\cite{{a}}.")

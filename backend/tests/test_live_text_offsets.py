"""An AI edit must land exactly, whatever characters come before it.

pycrdt counts UTF-8 bytes. Counting characters scrambled every edit made after the
first non-ASCII character of a file.
"""
import random

import pytest
from pycrdt import Doc, Map, Text

from app.services.collab_session import LATEX_FILES_KEY, CollabSession


def session(text: str) -> CollabSession:
    doc = Doc()
    doc.get(LATEX_FILES_KEY, type=Map)["main.tex"] = Text(text)
    return CollabSession("p", "o", doc)


@pytest.mark.parametrize("alphabet", ["ab c\n", "ab é–😀中\n"])
def test_random_edits_land_exactly_and_reach_peers(alphabet):
    rng = random.Random(7)
    for _ in range(400):
        old = [rng.choice(alphabet) for _ in range(rng.randint(0, 60))]
        new = list(old)
        for _ in range(rng.randint(1, 6)):
            i = rng.randint(0, len(new))
            new[i:i + rng.randint(0, 5)] = rng.choices(alphabet, k=rng.randint(0, 5))
        old_text, new_text = "".join(old), "".join(new)
        s = session(old_text)
        peer = Doc()
        peer.apply_update(s.encode_state_as_update())
        update = s.apply_text_to_file("main.tex", new_text, fallback_text=old_text)
        assert s.materialize_file_text("main.tex") == new_text
        if update:
            peer.apply_update(update)
            assert str(peer.get(LATEX_FILES_KEY, type=Map)["main.tex"]) == new_text


def test_replacing_a_whole_file_leaves_nothing_behind():
    s = session("naïve – café 😀")
    s.replace_file_text("main.tex", "new")
    assert s.materialize_file_text("main.tex") == "new"

"""format_attachment_blocks flavor selection.

The writing flavor (default) instructs real-LaTeX output (\\[...\\], tabular,
bibkeys) for the editor agents; the chat flavor targets the research/review
markdown+KaTeX renderers ($-math, markdown tables). The property worth pinning:
the DEFAULT stays byte-identical, so every pre-existing writing-mode caller is
untouched, and the retrieved-passage path is flavor-independent.

Run:
    pytest backend/tests/test_attachment_flavors.py
"""
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.agent.attachments import format_attachment_blocks  # noqa: E402

PDF = {"file_type": "pdf", "filename": "a.pdf", "content": "some extracted text"}
IMG = {"file_type": "image", "filename": "b.png", "content": "data:image/png;base64,xyz"}
RETRIEVED = {
    "file_type": "pdf",
    "filename": "c.pdf",
    "content": "full text",
    "retrieved": [{"section": "method", "text": "we trained for 300 epochs"}],
}


class TestChatFlavor:
    def test_image_guidance_uses_dollar_math_and_markdown_tables(self):
        blocks = format_attachment_blocks([IMG], flavor="chat")
        guidance = blocks[-1]
        assert "$...$" in guidance
        assert "markdown" in guidance.lower()
        assert "tabular" not in guidance

    def test_pdf_guidance_drops_bibkeys_and_slides(self):
        blocks = format_attachment_blocks([PDF], flavor="chat")
        guidance = blocks[-1]
        assert "bibkey" not in guidance
        assert "slide" not in guidance.lower()


class TestWritingFlavorUnchanged:
    def test_default_flavor_is_writing(self):
        assert format_attachment_blocks([PDF]) == format_attachment_blocks([PDF], flavor="writing")
        assert format_attachment_blocks([IMG]) == format_attachment_blocks([IMG], flavor="writing")

    def test_writing_guidance_keeps_latex_instructions(self):
        pdf_guidance = format_attachment_blocks([PDF])[-1]
        img_guidance = format_attachment_blocks([IMG])[-1]
        assert "bibkey" in pdf_guidance
        assert "tabular" in img_guidance


class TestFlavorIndependentParts:
    def test_retrieved_block_identical_across_flavors(self):
        writing = format_attachment_blocks([RETRIEVED])
        chat = format_attachment_blocks([RETRIEVED], flavor="chat")
        # Passage block AND retrieved-guidance are shared; only kind-guidance
        # for raw PDFs/images differs, and this attachment has neither.
        assert writing == chat

    def test_empty_input_stays_empty(self):
        assert format_attachment_blocks(None, flavor="chat") == []
        assert format_attachment_blocks([], flavor="chat") == []

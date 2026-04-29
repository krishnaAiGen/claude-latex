"""Extract text content from PDF files using PyMuPDF."""

import pymupdf


def extract_text_from_pdf(pdf_bytes: bytes) -> str:
    """Extract all text from a PDF file.

    Returns the concatenated text of all pages.
    """
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    pages = []
    for page in doc:
        pages.append(page.get_text())
    doc.close()
    return "\n".join(pages).strip()

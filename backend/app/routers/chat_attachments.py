"""Chat attachment upload endpoint — accepts PDF and images, stores in S3."""
import asyncio
import base64
import logging
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.middleware.auth import get_current_user
from app.services.s3_store import aput_object_bytes
from app.services.pdf_extract import extract_text_from_pdf
from app.services.attachment_ingest import ingest_pdf_attachment

router = APIRouter()
logger = logging.getLogger("routers.chat_attachments")

_ALLOWED_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg", ".webp"}
_MAX_FILE_SIZE = 20 * 1024 * 1024  # 20MB


def _s3_key(project_id: str, attachment_id: str, filename: str) -> str:
    return f"chat_attachments/{project_id}/{attachment_id}_{filename}"


async def _index_in_background(paper_id: str) -> None:
    """Chunk + embed a freshly-ingested attachment, off the request path.

    Uses its own session: the request's `db` is closed by the dependency as soon
    as the response is returned, and this outlives it. Failure is silent by
    design — the index rebuilds lazily on the first `deep_read`, so the worst case
    is the latency this was meant to hide, not a broken attachment.
    """
    from uuid import UUID

    from sqlalchemy import select

    from app.db import AsyncSessionLocal
    from app.models.research import ResearchPaper
    from app.services.deep_read import load_payload, load_stored_text

    try:
        async with AsyncSessionLocal() as db:
            paper = (await db.execute(
                select(ResearchPaper).where(ResearchPaper.id == UUID(str(paper_id)))
            )).scalar_one_or_none()
            if paper is None or paper.sections_json:
                return
            stored = await load_stored_text(paper, db)
            await load_payload(paper, db, stored_text=stored)
        logger.info("[attachment-index] indexed %s", paper_id)
    except Exception:
        logger.warning("[attachment-index] failed for %s", paper_id, exc_info=True)


@router.post("/projects/{project_id}/chat/attachment")
async def upload_chat_attachment(
    project_id: str,
    file: UploadFile,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Upload a PDF or image for use in a chat message. Stored in S3."""
    filename = file.filename or "attachment"
    ext = Path(filename).suffix.lower()

    if ext not in _ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type: {ext}. Allowed: {', '.join(_ALLOWED_EXTENSIONS)}",
        )

    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    if len(raw_bytes) > _MAX_FILE_SIZE:
        raise HTTPException(status_code=400, detail=f"File too large. Max: {_MAX_FILE_SIZE // (1024*1024)}MB")

    attachment_id = str(uuid4())

    # Store raw file in S3 (off the loop)
    s3_key = _s3_key(project_id, attachment_id, filename)
    await aput_object_bytes(s3_key, raw_bytes)

    # Process based on file type
    if ext == ".pdf":
        # PyMuPDF parsing is CPU-bound — run it off the event loop.
        text_content = await asyncio.to_thread(extract_text_from_pdf, raw_bytes)
        if not text_content.strip():
            # Almost always a scanned/image-only PDF: PyMuPDF finds no text layer
            # and there is no OCR in this path. Say so, and point at the workaround
            # that does work today (attach a page as an image — vision reads it).
            raise HTTPException(
                status_code=400,
                detail="No text could be read from this PDF. It looks like a scanned "
                       "or image-only document. Try attaching the page as an image "
                       "instead — images are read directly.",
            )

        # Add it to the project's collection so `deep_read` can retrieve inside it.
        # Best-effort: on failure the attachment still works as prompt text, it
        # just isn't deep-readable. Chunking/embedding is deferred to the first
        # deep_read, so an upload nobody asks about costs only the S3 write.
        ingested = await ingest_pdf_attachment(
            project_id, pdf_bytes=raw_bytes, text=text_content, filename=filename, db=db,
        )

        # Build the chunk index NOW, in the background. Retrieval is the only way
        # an attached PDF reaches the model, and a first read costs one embedding
        # pass over the whole document — a few seconds. Paying it here, while the
        # user is still typing their message, makes it free; paying it on the first
        # turn would stall every attach-and-ask before the first token.
        if ingested and ingested.get("paper_id"):
            asyncio.create_task(_index_in_background(ingested["paper_id"]))

        return {
            "attachment_id": attachment_id,
            "filename": filename,
            "file_type": "pdf",
            "content": text_content,
            "s3_key": s3_key,
            "size_bytes": len(raw_bytes),
            # Present when the PDF joined the collection — the agent reads it via
            # deep_read instead of having the whole document pasted into its prompt.
            "paper_id": (ingested or {}).get("paper_id"),
            "paper_title": (ingested or {}).get("title"),
        }
    else:
        # Image — base64 encode for vision model
        b64_data = base64.b64encode(raw_bytes).decode("utf-8")
        mime_type = {
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
        }.get(ext, "image/png")

        return {
            "attachment_id": attachment_id,
            "filename": filename,
            "file_type": "image",
            "content": f"data:{mime_type};base64,{b64_data}",
            "s3_key": s3_key,
            "size_bytes": len(raw_bytes),
        }

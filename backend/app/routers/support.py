"""In-app support submissions — title + message + optional screenshot/PDF.

Single multipart endpoint (avoids orphaned uploads): persist the row, store any
attachment in S3, then fire a best-effort notification email. Email failure
never fails the request — the DB row is the durable record.
"""

import logging
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db import get_db
from app.middleware.auth import get_current_user
from app.models.support import SupportRequest
from app.services.email_support import send_support_notification
from app.services.s3_store import get_s3

logger = logging.getLogger(__name__)
router = APIRouter()

_ALLOWED_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".gif"}
_MAX_FILE_SIZE = 20 * 1024 * 1024  # 20MB

_CONTENT_TYPES = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
}


@router.post("/support/requests")
async def create_support_request(
    title: str = Form(...),
    message: str = Form(...),
    file: UploadFile | None = File(default=None),
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    title = title.strip()
    message = message.strip()
    if not title or len(title) > 255:
        raise HTTPException(status_code=400, detail="Title is required (max 255 characters).")
    if not message or len(message) > 10000:
        raise HTTPException(status_code=400, detail="Message is required (max 10000 characters).")

    request_id = uuid4()

    attachment_bytes: bytes | None = None
    attachment_filename: str | None = None
    attachment_s3_key: str | None = None
    attachment_content_type: str | None = None

    if file is not None and file.filename:
        attachment_filename = file.filename
        ext = Path(attachment_filename).suffix.lower()
        if ext not in _ALLOWED_EXTENSIONS:
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported file type: {ext}. Allowed: {', '.join(sorted(_ALLOWED_EXTENSIONS))}",
            )

        attachment_bytes = await file.read()
        if not attachment_bytes:
            raise HTTPException(status_code=400, detail="Uploaded file is empty.")
        if len(attachment_bytes) > _MAX_FILE_SIZE:
            raise HTTPException(
                status_code=400,
                detail=f"File too large. Max: {_MAX_FILE_SIZE // (1024 * 1024)}MB",
            )

        attachment_content_type = _CONTENT_TYPES.get(ext, "application/octet-stream")
        attachment_s3_key = f"support_requests/{user['id']}/{request_id}_{attachment_filename}"
        get_s3().put_object(
            Bucket=settings.s3_bucket,
            Key=attachment_s3_key,
            Body=attachment_bytes,
            ContentType=attachment_content_type,
        )

    support = SupportRequest(
        id=request_id,
        user_id=user["id"],
        title=title,
        message=message,
        attachment_s3_key=attachment_s3_key,
        attachment_filename=attachment_filename,
        attachment_content_type=attachment_content_type,
        attachment_size_bytes=len(attachment_bytes) if attachment_bytes else None,
    )
    db.add(support)
    await db.commit()

    # Best-effort notification — never fail the request on email problems.
    send_support_notification(
        from_user_email=user["email"],
        from_user_name=user.get("name"),
        title=title,
        message=message,
        attachment_bytes=attachment_bytes,
        attachment_filename=attachment_filename,
    )

    return {"request_id": str(request_id), "created_at": support.created_at.isoformat()}

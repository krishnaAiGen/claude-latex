"""Resend-backed notification for in-app support submissions.

Mirrors the call style in app/services/auth.py (send_otp_email) and the invite
email in app/routers/collaboration.py. Best-effort: a missing API key or a send
failure is logged and swallowed so it never breaks the request that triggered it.
"""

import base64
import html
import logging

from app.config import settings

logger = logging.getLogger(__name__)

def _from() -> str:
    return settings.email_from


def _support_recipient() -> str:
    return settings.support_email or settings.admin_email


def send_support_notification(
    *,
    from_user_email: str,
    from_user_name: str | None,
    title: str,
    message: str,
    attachment_bytes: bytes | None = None,
    attachment_filename: str | None = None,
) -> bool:
    """Email a support submission to the support address. Returns True if sent."""
    if not settings.resend_api_key:
        logger.warning("RESEND_API_KEY not set — support email not sent (title=%r)", title)
        return False

    try:
        import resend
        resend.api_key = settings.resend_api_key

        display = from_user_name or from_user_email
        safe_title = html.escape(title)
        safe_message = html.escape(message).replace("\n", "<br>")
        safe_from = html.escape(f"{display} <{from_user_email}>")

        payload: dict = {
            "from": _from(),
            "to": _support_recipient(),
            "reply_to": from_user_email,
            "subject": f"[Support] {title}",
            "html": f"""<!DOCTYPE html>
<html>
<body style="font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;background:#f8f8f8;margin:0;padding:40px 20px;">
  <div style="max-width:560px;margin:0 auto;background:#fff;border-radius:12px;padding:32px;box-shadow:0 2px 8px rgba(0,0,0,0.08);">
    <h1 style="font-size:20px;color:#111;margin:0 0 4px;">New support request</h1>
    <p style="color:#666;font-size:13px;margin:0 0 24px;">From {safe_from}</p>
    <p style="font-size:12px;text-transform:uppercase;letter-spacing:.06em;color:#999;margin:0 0 4px;">Title</p>
    <p style="font-size:16px;color:#111;font-weight:600;margin:0 0 20px;">{safe_title}</p>
    <p style="font-size:12px;text-transform:uppercase;letter-spacing:.06em;color:#999;margin:0 0 4px;">Message</p>
    <p style="font-size:14px;color:#333;line-height:1.6;margin:0;">{safe_message}</p>
  </div>
</body>
</html>""",
        }

        if attachment_bytes and attachment_filename:
            payload["attachments"] = [{
                "filename": attachment_filename,
                "content": base64.b64encode(attachment_bytes).decode("utf-8"),
            }]

        resend.Emails.send(payload)
        return True
    except Exception as exc:
        logger.error("Failed to send support notification (title=%r): %s", title, exc)
        return False

"""Resend-backed confirmation emails for paid workshop registrations.

Mirrors app/services/email_support.py: synchronous, best-effort, and it never
raises — a missing API key or a Resend outage must not turn a SUCCESSFUL payment
into an error response. Dispatch via BackgroundTasks (as auth.py does for the
welcome email) so the send never sits in the request path.

Called only when apply_workshop_payment_success reports `confirmed_now`, so a
duplicate webhook doesn't re-mail everybody.
"""

import html
import logging

from app.config import settings

logger = logging.getLogger(__name__)

def _from() -> str:
    return settings.email_from_branded


def _admin_recipient() -> str:
    return settings.support_email or settings.admin_email


def send_workshop_confirmation(
    *,
    email: str,
    name: str,
    code: str,
    workshop_title: str,
    when: str | None = None,
) -> bool:
    """Email one participant their attendee code. Returns True if handed to Resend."""
    if not settings.resend_api_key:
        logger.warning("RESEND_API_KEY not set — workshop confirmation not sent to %s", email)
        return False

    try:
        import resend
        resend.api_key = settings.resend_api_key

        safe_name = html.escape(name.split(" ")[0] or name)
        safe_title = html.escape(workshop_title)
        safe_code = html.escape(code)
        when_row = (
            f'<p style="font-size:14px;color:#333;margin:0 0 24px;">{html.escape(when)}</p>'
            if when else ""
        )

        resend.Emails.send({
            "from": _from(),
            "to": email,
            "subject": f"You're registered — {workshop_title}",
            "html": f"""<!DOCTYPE html>
<html>
<body style="font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;background:#f8f8f8;margin:0;padding:40px 20px;">
  <div style="max-width:560px;margin:0 auto;background:#fff;border-radius:12px;padding:32px;box-shadow:0 2px 8px rgba(0,0,0,0.08);">
    <h1 style="font-size:20px;color:#111;margin:0 0 4px;">You're in, {safe_name}</h1>
    <p style="color:#666;font-size:14px;margin:0 0 20px;">Your seat at <strong>{safe_title}</strong> is confirmed.</p>
    {when_row}
    <p style="font-size:12px;text-transform:uppercase;letter-spacing:.06em;color:#999;margin:0 0 8px;">Your registration code</p>
    <p style="font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:30px;letter-spacing:.18em;color:#111;font-weight:700;margin:0 0 8px;">{safe_code}</p>
    <p style="font-size:13px;color:#666;line-height:1.6;margin:0 0 24px;">Keep this code — it's how you'll join the session and the workshop group. It's personal to you.</p>
    <p style="font-size:13px;color:#666;line-height:1.6;margin:0;">Joining details go out on WhatsApp before the session. Questions? Just reply to this email.</p>
  </div>
</body>
</html>""",
        })
        return True
    except Exception as e:
        logger.warning("Failed to send workshop confirmation to %s: %r", email, e)
        return False


def send_workshop_admin_notification(
    *,
    workshop_title: str,
    workshop_code: str,
    seats: int,
    total_amount: int,
    currency: str,
    price_tier: str,
    seats_sold: int,
    contact_email: str,
    participants: list[dict],
) -> bool:
    """Summarise one paid registration to the support/admin address."""
    recipient = _admin_recipient()
    if not settings.resend_api_key or not recipient:
        return False

    try:
        import resend
        resend.api_key = settings.resend_api_key

        symbol = "₹" if currency == "INR" else "$"
        rows = "".join(
            f"<tr>"
            f'<td style="padding:6px 10px;border-bottom:1px solid #eee;font-size:13px;">{html.escape(p.get("name", ""))}</td>'
            f'<td style="padding:6px 10px;border-bottom:1px solid #eee;font-size:13px;">{html.escape(p.get("email", ""))}</td>'
            f'<td style="padding:6px 10px;border-bottom:1px solid #eee;font-size:13px;">{html.escape(p.get("university", ""))}</td>'
            f'<td style="padding:6px 10px;border-bottom:1px solid #eee;font-size:13px;">{html.escape(p.get("role", ""))}</td>'
            f'<td style="padding:6px 10px;border-bottom:1px solid #eee;font-family:monospace;font-size:13px;">{html.escape(p.get("code") or "")}</td>'
            f"</tr>"
            for p in participants
        )

        resend.Emails.send({
            "from": _from(),
            "to": recipient,
            "reply_to": contact_email,
            "subject": f"[Workshop] {seats} seat(s) — {workshop_code} ({price_tier})",
            "html": f"""<!DOCTYPE html>
<html>
<body style="font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;background:#f8f8f8;margin:0;padding:40px 20px;">
  <div style="max-width:680px;margin:0 auto;background:#fff;border-radius:12px;padding:32px;">
    <h1 style="font-size:18px;color:#111;margin:0 0 4px;">New workshop registration</h1>
    <p style="color:#666;font-size:13px;margin:0 0 20px;">{html.escape(workshop_title)} ({html.escape(workshop_code)})</p>
    <p style="font-size:14px;color:#333;margin:0 0 20px;">
      {seats} seat(s) · {price_tier} tier · {symbol}{total_amount / 100:.2f} total · {seats_sold} seats sold so far
    </p>
    <table style="width:100%;border-collapse:collapse;">
      <tr style="text-align:left;color:#999;font-size:11px;text-transform:uppercase;letter-spacing:.06em;">
        <th style="padding:6px 10px;">Name</th><th style="padding:6px 10px;">Email</th>
        <th style="padding:6px 10px;">University</th><th style="padding:6px 10px;">Role</th>
        <th style="padding:6px 10px;">Code</th>
      </tr>
      {rows}
    </table>
  </div>
</body>
</html>""",
        })
        return True
    except Exception as e:
        logger.warning("Failed to send workshop admin notification: %r", e)
        return False


def send_registration_emails(
    *,
    workshop_title: str,
    workshop_code: str,
    when: str | None,
    seats: int,
    total_amount: int,
    currency: str,
    price_tier: str,
    seats_sold: int,
    contact_email: str,
    participants: list[dict],
) -> None:
    """One background task covering the whole registration: a code email to each
    participant, then the admin summary. Never raises."""
    for p in participants:
        if not p.get("code"):
            continue
        send_workshop_confirmation(
            email=p["email"],
            name=p.get("name") or p["email"],
            code=p["code"],
            workshop_title=workshop_title,
            when=when,
        )
    send_workshop_admin_notification(
        workshop_title=workshop_title,
        workshop_code=workshop_code,
        seats=seats,
        total_amount=total_amount,
        currency=currency,
        price_tier=price_tier,
        seats_sold=seats_sold,
        contact_email=contact_email,
        participants=participants,
    )

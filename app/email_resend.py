# Sends Minutes of Meeting emails through the Resend Python SDK.

import logging
import resend

logger = logging.getLogger(__name__)


def send_mom_email(
    api_key: str,
    from_email: str,
    to_email: str,
    subject: str,
    html_body: str,
    text_body: str,
) -> str:
    """Send an HTML + plain-text MoM email via Resend and return the message id."""
    if not api_key.strip():
        raise ValueError("RESEND_API_KEY is not configured")
    if not to_email.strip():
        raise ValueError("MOM_RECIPIENT_EMAIL is not configured")

    resend.api_key = api_key.strip()
    response = resend.Emails.send(
        {
            "from": from_email.strip() or "onboarding@resend.dev",
            "to": [to_email.strip()],
            "subject": subject,
            "html": html_body,
            "text": text_body,
        }
    )

    email_id = (
        response.get("id", "")
        if isinstance(response, dict)
        else getattr(response, "id", "")
    )
    logger.info("Sent MoM email to %s (id=%s)", to_email, email_id or "unknown")
    return str(email_id)

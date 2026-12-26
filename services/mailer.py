"""Optional SMTP email helper for password reset / notifications."""
import smtplib
import ssl
from email.message import EmailMessage
from typing import Dict, Tuple


def send_email(email_config: Dict, to_email: str, subject: str, body: str) -> Tuple[bool, str]:
    """Send an email via SMTP_SSL when configured; otherwise report unconfigured cleanly."""
    if not email_config:
        return False, "SMTP not configured"
    server = (email_config.get("smtp_server") or "").strip()
    sender = (email_config.get("sender") or "").strip()
    password = email_config.get("password") or ""
    port = int(email_config.get("smtp_port") or 465)
    if not server or not sender or not password:
        return False, "SMTP credentials incomplete"

    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = to_email
    msg["Subject"] = subject
    msg.set_content(body)

    try:
        ctx = ssl.create_default_context()
        if port == 465:
            with smtplib.SMTP_SSL(server, port, context=ctx, timeout=10) as smtp:
                smtp.login(sender, password)
                smtp.send_message(msg)
        else:
            with smtplib.SMTP(server, port, timeout=10) as smtp:
                smtp.starttls(context=ctx)
                smtp.login(sender, password)
                smtp.send_message(msg)
        return True, "sent"
    except Exception as e:
        return False, str(e)

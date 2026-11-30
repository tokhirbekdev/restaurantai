"""Minimal SMTP delivery for account recovery messages."""
from email.message import EmailMessage
import logging
import os
import smtplib
import ssl
from urllib.parse import quote


logger = logging.getLogger(__name__)


def send_password_reset_email(email: str, token: str) -> bool:
    host = os.getenv("SMTP_HOST", "").strip()
    sender = os.getenv("SMTP_FROM", "").strip()
    if not host or not sender:
        logger.warning("Password reset email not sent because SMTP_HOST or SMTP_FROM is not configured")
        return False

    try:
        port = int(os.getenv("SMTP_PORT", "587"))
        use_ssl = os.getenv("SMTP_USE_SSL", "false").strip().lower() in {"1", "true", "yes"}
        starttls = os.getenv("SMTP_STARTTLS", "true").strip().lower() in {"1", "true", "yes"}
        frontend_url = os.getenv("FRONTEND_PUBLIC_URL", "http://localhost:3000").strip().rstrip("/")
        link = f"{frontend_url}/reset-password?token={quote(token, safe='')}"
        message = EmailMessage()
        message["Subject"] = "Reset your RestaurantAI password"
        message["From"] = sender
        message["To"] = email
        message.set_content(
            "We received a request to reset your RestaurantAI password. "
            f"Use this one-time link within 30 minutes: {link}\n\n"
            "If you did not request this, you can ignore this message."
        )
        smtp_class = smtplib.SMTP_SSL if use_ssl else smtplib.SMTP
        with smtp_class(host, port, timeout=10) as smtp:
            if not use_ssl and starttls:
                smtp.starttls(context=ssl.create_default_context())
            username = os.getenv("SMTP_USERNAME", "").strip()
            password = os.getenv("SMTP_PASSWORD", "")
            if username:
                smtp.login(username, password)
            smtp.send_message(message)
        return True
    except Exception as exc:
        logger.warning("Password reset email delivery failed exception_type=%s", type(exc).__name__)
        return False


def send_email_verification(email: str, token: str) -> bool:
    host = os.getenv("SMTP_HOST", "").strip()
    sender = os.getenv("SMTP_FROM", "").strip()
    if not host or not sender:
        logger.warning("Verification email not sent because SMTP_HOST or SMTP_FROM is not configured")
        return False
    try:
        port = int(os.getenv("SMTP_PORT", "587"))
        use_ssl = os.getenv("SMTP_USE_SSL", "false").strip().lower() in {"1", "true", "yes"}
        starttls = os.getenv("SMTP_STARTTLS", "true").strip().lower() in {"1", "true", "yes"}
        frontend_url = os.getenv("FRONTEND_PUBLIC_URL", "http://localhost:3000").strip().rstrip("/")
        link = f"{frontend_url}/verify-email?token={quote(token, safe='')}"
        message = EmailMessage()
        message["Subject"] = "Verify your RestaurantAI email"
        message["From"] = sender
        message["To"] = email
        message.set_content(
            "Verify your email address to activate your RestaurantAI account. "
            f"This one-time link expires in 24 hours: {link}\n\n"
            "If you did not create this account, you can ignore this message."
        )
        smtp_class = smtplib.SMTP_SSL if use_ssl else smtplib.SMTP
        with smtp_class(host, port, timeout=10) as smtp:
            if not use_ssl and starttls:
                smtp.starttls(context=ssl.create_default_context())
            username = os.getenv("SMTP_USERNAME", "").strip()
            password = os.getenv("SMTP_PASSWORD", "")
            if username:
                smtp.login(username, password)
            smtp.send_message(message)
        return True
    except Exception as exc:
        logger.warning("Verification email delivery failed exception_type=%s", type(exc).__name__)
        return False


def send_employee_invitation_email(email: str, full_name: str, restaurant_name: str, token: str, expires_at: str) -> bool:
    host = os.getenv("SMTP_HOST", "").strip()
    sender = os.getenv("SMTP_FROM", "").strip()
    if not host or not sender:
        logger.warning("Invitation email not sent because SMTP_HOST or SMTP_FROM is not configured")
        return False
    try:
        port = int(os.getenv("SMTP_PORT", "587"))
        use_ssl = os.getenv("SMTP_USE_SSL", "false").strip().lower() in {"1", "true", "yes"}
        starttls = os.getenv("SMTP_STARTTLS", "true").strip().lower() in {"1", "true", "yes"}
        frontend_url = os.getenv("FRONTEND_PUBLIC_URL", "http://localhost:3000").strip().rstrip("/")
        link = f"{frontend_url}/accept-invitation?token={quote(token, safe='')}"
        message = EmailMessage()
        message["Subject"] = f"Join {restaurant_name} on RestaurantAI"
        message["From"] = sender
        message["To"] = email
        message.set_content(
            f"Hello {full_name},\n\nYou have been invited to join {restaurant_name} on RestaurantAI. "
            f"Accept the invitation and create or link your account here: {link}\n\n"
            f"This one-time invitation expires at {expires_at} UTC."
        )
        smtp_class = smtplib.SMTP_SSL if use_ssl else smtplib.SMTP
        with smtp_class(host, port, timeout=10) as smtp:
            if not use_ssl and starttls:
                smtp.starttls(context=ssl.create_default_context())
            username = os.getenv("SMTP_USERNAME", "").strip()
            password = os.getenv("SMTP_PASSWORD", "")
            if username:
                smtp.login(username, password)
            smtp.send_message(message)
        return True
    except Exception as exc:
        logger.warning("Invitation email delivery failed exception_type=%s", type(exc).__name__)
        return False

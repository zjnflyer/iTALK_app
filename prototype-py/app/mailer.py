"""Verification-code delivery for the iTALK user system.

Transport priority:
1. Local dev-echo path (returns ``dev_code`` when ``ITALK_DEV_ECHO_OTP=1`` and
   ``ITALK_ALLOW_TEST_MODE=1`` outside production).
2. Resend REST API (``POST https://api.resend.com/emails``) when both
   ``RESEND_API_KEY`` and ``ITALK_MAIL_FROM`` are configured.
3. Optional SMTP fallback for self-hosted / staging use when
   ``ITALK_SMTP_HOST`` and ``ITALK_MAIL_FROM`` are configured.
"""

from __future__ import annotations

import os
import smtplib
import ssl
from email.message import EmailMessage

import httpx

from .errors import ApiError

RESEND_API_URL = "https://api.resend.com/emails"
RESEND_USER_AGENT = "iTALK/1.0"


def _truthy(name: str) -> bool:
    return os.getenv(name, "0").strip().lower() in ("1", "true", "yes", "on")


def dev_echo_enabled() -> bool:
    """Only honour dev echo when the local test-mode switch is also on."""
    if os.getenv("ITALK_ENV", "").strip().lower() == "production":
        return False
    return _truthy("ITALK_DEV_ECHO_OTP") and _truthy("ITALK_ALLOW_TEST_MODE")


def _resend_configured() -> bool:
    return bool(
        os.getenv("RESEND_API_KEY", "").strip()
        and os.getenv("ITALK_MAIL_FROM", "").strip()
    )


def _smtp_configured() -> bool:
    return bool(os.getenv("ITALK_SMTP_HOST", "").strip() and os.getenv("ITALK_MAIL_FROM", "").strip())


def active_transport() -> str:
    """Return the active mail transport name without exposing secrets."""
    if dev_echo_enabled():
        return "dev_echo"
    if _resend_configured():
        return "resend"
    if _smtp_configured():
        return "smtp"
    return "none"


def _build_message_parts(code: str, purpose: str) -> tuple[str, str, str]:
    action = "注册试用名额" if purpose == "signup" else "重置手势密码"
    subject = f"iTALK 验证码：{code}"
    text = (
        "你好，\n\n"
        f"你正在{action}，验证码是：{code}\n"
        "验证码 10 分钟内有效，仅可使用一次。请勿转发给他人。\n\n"
        "如果这不是你本人的操作，请忽略本邮件。\n\n"
        "即席 iTALK"
    )
    html = (
        '<div style="font-family:-apple-system,BlinkMacSystemFont,Segoe UI,Roboto,sans-serif;'
        'max-width:480px;margin:0 auto;padding:24px;color:#1f2328;">'
        '<h2 style="margin:0 0 12px;font-size:20px;">即席 iTALK</h2>'
        f'<p style="margin:0 0 16px;font-size:15px;line-height:1.6;">你正在<strong>{action}</strong>，你的 6 位验证码是：</p>'
        '<div style="font-size:32px;font-weight:700;letter-spacing:6px;padding:14px 18px;'
        'background:#f4f2ee;border-radius:10px;text-align:center;margin:0 0 16px;">'
        f"{code}</div>"
        '<p style="margin:0 0 8px;font-size:13px;color:#57606a;">验证码 10 分钟内有效，仅可使用一次，请勿转发给他人。</p>'
        '<p style="margin:0;font-size:13px;color:#57606a;">如果这不是你本人的操作，请忽略本邮件。</p>'
        "</div>"
    )
    return subject, text, html


def _send_via_resend(to_email: str, code: str, purpose: str) -> None:
    api_key = os.getenv("RESEND_API_KEY", "").strip()
    sender = os.getenv("ITALK_MAIL_FROM", "").strip()
    subject, text, html = _build_message_parts(code, purpose)
    try:
        resp = httpx.post(
            RESEND_API_URL,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "User-Agent": RESEND_USER_AGENT,
            },
            json={
                "from": sender,
                "to": [to_email],
                "subject": subject,
                "text": text,
                "html": html,
            },
            timeout=15.0,
        )
    except Exception as exc:  # noqa: BLE001 - surface as a friendly API error
        raise ApiError(
            "验证码邮件发送失败，请稍后重试。",
            503,
            "MAIL_SEND_FAILED",
        ) from exc
    if resp.status_code >= 400:
        raise ApiError(
            f"验证码邮件发送失败，请稍后重试。（HTTP {resp.status_code}）",
            503,
            "MAIL_SEND_FAILED",
        )


def _send_via_smtp(to_email: str, code: str, purpose: str) -> None:
    host = os.getenv("ITALK_SMTP_HOST", "").strip()
    port = int(os.getenv("ITALK_SMTP_PORT", "465") or "465")
    user = os.getenv("ITALK_SMTP_USER", "").strip()
    password = os.getenv("ITALK_SMTP_PASSWORD", "")
    sender = os.getenv("ITALK_MAIL_FROM", "").strip()

    subject, text, _html = _build_message_parts(code, purpose)
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = to_email
    msg.set_content(text)
    try:
        context = ssl.create_default_context()
        if port == 465:
            with smtplib.SMTP_SSL(host, port, timeout=15, context=context) as smtp:
                if user:
                    smtp.login(user, password)
                smtp.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=15) as smtp:
                smtp.ehlo()
                if smtp.has_extn("starttls"):
                    smtp.starttls(context=context)
                    smtp.ehlo()
                if user:
                    smtp.login(user, password)
                smtp.send_message(msg)
    except Exception as exc:  # noqa: BLE001 - surface as a friendly API error
        raise ApiError(
            f"验证码邮件发送失败，请稍后重试。（{str(exc)[:80]}）",
            503,
            "MAIL_SEND_FAILED",
        ) from exc


def send_verification_code(to_email: str, code: str, purpose: str) -> None:
    """Send a 6-digit verification code. Raises ApiError(503) when not configured."""
    if dev_echo_enabled():
        # The OTP is returned in the HTTP response instead of being e-mailed.
        return
    if _resend_configured():
        _send_via_resend(to_email, code, purpose)
        return
    if _smtp_configured():
        _send_via_smtp(to_email, code, purpose)
        return
    raise ApiError(
        "验证码邮件服务尚未配置，请联系管理员或稍后再试。",
        503,
        "MAIL_UNAVAILABLE",
    )

"""Verification-code delivery for the iTALK user system.

Local development uses the dev-echo path (the API returns ``dev_code`` when both
``ITALK_DEV_ECHO_OTP=1`` and ``ITALK_ALLOW_TEST_MODE=1`` are set).  A minimal
SMTP transport is included for self-hosted / staging use; production on EdgeOne
Makers can plug in Tencent Cloud SES behind the same ``send_verification_code``
function later (see iTALK_User_System_Design.md).
"""

from __future__ import annotations

import os
import smtplib
import ssl
from email.message import EmailMessage

from .errors import ApiError


def _truthy(name: str) -> bool:
    return os.getenv(name, "0").strip().lower() in ("1", "true", "yes", "on")


def dev_echo_enabled() -> bool:
    """Only honour dev echo when the local test-mode switch is also on."""
    if os.getenv("ITALK_ENV", "").strip().lower() == "production":
        return False
    return _truthy("ITALK_DEV_ECHO_OTP") and _truthy("ITALK_ALLOW_TEST_MODE")


def _smtp_configured() -> bool:
    return bool(os.getenv("ITALK_SMTP_HOST") and os.getenv("ITALK_MAIL_FROM"))


def send_verification_code(to_email: str, code: str, purpose: str) -> None:
    """Send a 6-digit verification code. Raises ApiError(503) when not configured."""
    if dev_echo_enabled():
        # The OTP is returned in the HTTP response instead of being e-mailed.
        return
    if not _smtp_configured():
        raise ApiError(
            "验证码邮件服务尚未配置，请联系管理员或稍后再试。",
            503,
            "MAIL_UNAVAILABLE",
        )

    host = os.getenv("ITALK_SMTP_HOST", "").strip()
    port = int(os.getenv("ITALK_SMTP_PORT", "465") or "465")
    user = os.getenv("ITALK_SMTP_USER", "").strip()
    password = os.getenv("ITALK_SMTP_PASSWORD", "")
    sender = os.getenv("ITALK_MAIL_FROM", "").strip()

    action = "注册试用名额" if purpose == "signup" else "重置手势密码"
    msg = EmailMessage()
    msg["Subject"] = f"iTALK 验证码：{code}"
    msg["From"] = sender
    msg["To"] = to_email
    msg.set_content(
        "你好，\n\n"
        f"你正在{action}，验证码是：{code}\n"
        "验证码 10 分钟内有效，仅可使用一次。请勿转发给他人。\n\n"
        "如果这不是你本人的操作，请忽略本邮件。\n\n"
        "即席 iTALK"
    )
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

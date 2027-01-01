"""Async SMTP mailer for registration email verification codes."""
from __future__ import annotations

import asyncio
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr

from .config import get_smtp_config


class MailerError(RuntimeError):
    """Raised when SMTP is not configured or sending email fails."""


def _send_email_sync(to_email: str, subject: str, text_body: str, html_body: str = "") -> None:
    cfg = get_smtp_config()
    host = cfg["host"]
    from_addr = cfg["from_addr"]
    if not host or not from_addr:
        raise MailerError("系统尚未配置 SMTP 发信服务，请联系管理员在环境变量中配置 SMTP_HOST / SMTP_USER / SMTP_PASSWORD")

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr(("文枢", from_addr))
    msg["To"] = to_email
    msg.set_content(text_body)
    if html_body:
        msg.add_alternative(html_body, subtype="html")

    port = int(cfg["port"])
    user = cfg["user"]
    password = cfg["password"]
    try:
        if cfg["use_ssl"]:
            ctx = ssl.create_default_context()
            with smtplib.SMTP_SSL(host, port, timeout=15, context=ctx) as server:
                if user and password:
                    server.login(user, password)
                server.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=15) as server:
                server.ehlo()
                if cfg["use_tls"]:
                    ctx = ssl.create_default_context()
                    server.starttls(context=ctx)
                    server.ehlo()
                if user and password:
                    server.login(user, password)
                server.send_message(msg)
    except Exception as exc:
        raise MailerError(f"邮件发送失败：{exc}") from exc


async def send_email(to_email: str, subject: str, text_body: str, html_body: str = "") -> None:
    await asyncio.to_thread(_send_email_sync, to_email, subject, text_body, html_body)


async def send_verification_email(
    to_email: str,
    code: str,
    ttl_minutes: int = 10,
    purpose: str = "register",
) -> None:
    if purpose == "reset_password":
        subject = f"文枢 密码重置验证码：{code}"
        action_desc = "重置「文枢」账户登录密码"
        heading = "文枢 · 密码重置验证"
        warn_text = f"验证码有效期为 {ttl_minutes} 分钟，请勿转发给他人。如非本人操作，您的账户密码不会被修改，请忽略本邮件。"
    else:
        subject = f"文枢 注册验证码：{code}"
        action_desc = "注册「文枢」多智能体学术写作工作台"
        heading = "文枢 · 邮箱验证"
        warn_text = f"验证码有效期为 {ttl_minutes} 分钟，请勿转发给他人。如非本人操作请忽略本邮件。"

    text_body = (
        f"您好！\n\n"
        f"您正在{action_desc}，本次邮箱验证码为：{code}\n"
        f"验证码将在 {ttl_minutes} 分钟后失效，请勿向他人泄露。\n\n"
        f"如非本人操作，请忽略此邮件。"
    )
    html_body = (
        f"<div style='font-family:-apple-system,Segoe UI,Roboto,sans-serif;max-width:520px;margin:0 auto;"
        f"padding:24px;border:1px solid #e5e7eb;border-radius:12px;'>"
        f"<h2 style='margin:0 0 12px;color:#111827;'>{heading}</h2>"
        f"<p style='color:#4b5563;font-size:14px;line-height:1.6;'>"
        f"您正在{action_desc}，请在页面输入以下验证码完成验证：</p>"
        f"<div style='font-size:28px;font-weight:700;letter-spacing:6px;color:#2563eb;"
        f"background:#eff6ff;padding:14px 20px;border-radius:8px;text-align:center;margin:16px 0;'>"
        f"{code}</div>"
        f"<p style='color:#6b7280;font-size:12px;'>{warn_text}</p>"
        f"</div>"
    )
    await send_email(to_email, subject, text_body, html_body)

"""Sending mail: password reset, email confirmation at sign-up, and sign-in by email code.

SMTP only. Sending services (Resend, SES, Postmark…) and in-house mail servers all accept SMTP,
so there is no adapter per service. smtplib is synchronous, so it runs in a thread. Routes send
after the response has gone out (BackgroundTasks): the response does not wait when SMTP takes
seconds, and the time taken does not reveal whether an account exists.

Each mail carries plain text and HTML. The HTML fills the slots of the one template
`mail_assets/layout.html`, and the logo is a PNG attached to the mail (CID), because mail apps
do not render SVG and block or delay remote images.
"""

import asyncio
import html
import logging
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parseaddr
from pathlib import Path
from string import Template

from . import config

log = logging.getLogger(__name__)

TIMEOUT_SECONDS = 20
RESET_MINUTES = 60
CONFIRM_HOURS = 24
# Short, because a code has only 6 digits. With the cap on wrong tries (routes/email_codes.py) this
# stops guessing
CODE_MINUTES = 10


_ASSETS = Path(__file__).parent / "mail_assets"
_LAYOUT = Template((_ASSETS / "layout.html").read_text())
_MARK = (_ASSETS / "mark.png").read_bytes()
_MARK_ID = "sergo-mark@sergo"
_FONT = "-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif"
_MONO = "ui-monospace,'SFMono-Regular',Menlo,Consolas,'Liberation Mono',monospace"


def enabled() -> bool:
    return bool(config.SMTP_HOST)


def link(path: str, token: str) -> str:
    """Returns the console URL + path + #token.

    The token is in the fragment so that it stays out of the access logs of web servers and
    proxies.
    """
    return f"{config.PUBLIC_URL}{path}#{token}"


def _deliver(msg: EmailMessage) -> None:
    context = ssl.create_default_context()
    if config.SMTP_SECURITY == "tls":
        smtp = smtplib.SMTP_SSL(config.SMTP_HOST, config.SMTP_PORT, timeout=TIMEOUT_SECONDS,
                                context=context)
    else:
        smtp = smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=TIMEOUT_SECONDS)
    with smtp:
        if config.SMTP_SECURITY == "starttls":
            smtp.starttls(context=context)
        if config.SMTP_USERNAME:
            smtp.login(config.SMTP_USERNAME, config.SMTP_PASSWORD)
        smtp.send_message(msg)


def _button(label: str, href: str) -> str:
    # Wrapped in a table so it still looks like a button in mail apps that drop the padding of
    # an <a> (Outlook)
    return ('<table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr>'
            '<td style="border-radius:8px;background:#22252b;">'
            f'<a href="{html.escape(href)}" style="display:inline-block;padding:11px 20px;'
            f'font:600 14px/20px {_FONT};color:#ffffff;text-decoration:none;border-radius:8px;">'
            f'{html.escape(label)}</a></td></tr></table>')


def _plain_link(href: str) -> str:
    """Returns the link as text to copy, for apps where the button does not work."""
    return ("If the button doesn't work, copy this link into your browser:<br>"
            f'<a href="{html.escape(href)}" style="color:#2f6feb;word-break:break-all;">'
            f"{html.escape(href)}</a>")


def _page(*, title: str, preview: str, heading: str, lead: str, main: str, note: str,
          footer: str) -> str:
    """Builds the HTML version. lead, main, note and footer are HTML already: the caller escapes."""
    return _LAYOUT.substitute(title=html.escape(title), preview=html.escape(preview),
                              heading=html.escape(heading), lead=lead, main=main, note=note,
                              footer=footer, font=_FONT, mark=_MARK_ID)


async def send(to: str, subject: str, body: str, page: str | None = None) -> None:
    """Sends one mail. A failure is only logged.

    The recipient can ask again, and the response has already gone out, so there is nobody to
    tell. With `page`, the mail carries text and HTML together (multipart/alternative), and apps
    that read text only show `body`.
    """
    msg = EmailMessage()
    msg["From"] = config.MAIL_FROM
    msg["To"] = to
    msg["Subject"] = subject
    msg["Date"] = formatdate(usegmt=True)
    domain = parseaddr(config.MAIL_FROM)[1].rpartition("@")[2] or None
    msg["Message-ID"] = make_msgid(domain=domain)
    msg.set_content(body)
    if page:
        msg.add_alternative(page, subtype="html")
        # It has to be inline, or it shows as an attachment: a filename alone makes it one
        msg.get_payload()[1].add_related(_MARK, maintype="image", subtype="png", cid=f"<{_MARK_ID}>",
                                         disposition="inline", filename="sergo.png")
    try:
        await asyncio.to_thread(_deliver, msg)
    except (smtplib.SMTPException, OSError) as e:
        log.warning("mail to %s failed: %s", to, e)
        return
    log.info("sent mail to %s: %s", to, subject)


async def send_password_reset(to: str, token: str) -> None:
    href = link("reset-password", token)
    await send(to, "Reset your Sergo password", (
        f"Someone asked to reset the password for {to} on Sergo.\n\n"
        f"To choose a new password, open this link within {RESET_MINUTES} minutes:\n"
        f"{href}\n\n"
        "If it wasn't you, ignore this email. Your password stays the same.\n"
    ), _page(
        title="Reset your Sergo password", preview=f"The link works for {RESET_MINUTES} minutes.",
        heading="Reset your password",
        lead=f"Someone asked to reset the password for <b>{html.escape(to)}</b> on Sergo.",
        main=_button("Choose a new password", href),
        note=f"The link works once, for {RESET_MINUTES} minutes.<br><br>{_plain_link(href)}",
        footer="If it wasn't you, ignore this email. Your password stays the same.",
    ))


async def send_signup_confirmation(to: str, token: str) -> None:
    href = link("signup/confirm", token)
    await send(to, "Confirm your email for Sergo", (
        "To finish creating your Sergo account, open this link within "
        f"{CONFIRM_HOURS} hours:\n"
        f"{href}\n\n"
        "If you didn't sign up, ignore this email. No account is created.\n"
    ), _page(
        title="Confirm your email for Sergo", preview=f"The link works for {CONFIRM_HOURS} hours.",
        heading="Confirm your email",
        lead=f"To finish creating your Sergo account, confirm <b>{html.escape(to)}</b>.",
        main=_button("Confirm email", href),
        note=f"The link works for {CONFIRM_HOURS} hours.<br><br>{_plain_link(href)}",
        footer="If you didn't sign up, ignore this email. No account is created.",
    ))


async def send_email_code(to: str, code: str, token: str) -> None:
    # The code is in the subject too, so it can be typed from the notification alone. The mail
    # does not say whether an account exists: it goes to whoever owns the address
    href = link("login/link", token)
    await send(to, f"Your Sergo code: {code}", (
        f"Your code for Sergo:\n\n    {code}\n\n"
        "Enter it where you asked for it, or open this link to continue in this browser:\n"
        f"{href}\n\n"
        f"The code and the link work once, for {CODE_MINUTES} minutes.\n"
        "If you didn't ask for this, ignore this email.\n"
    ), _page(
        title=f"Your Sergo code: {code}", preview=f"It works once, for {CODE_MINUTES} minutes.",
        heading="Your code for Sergo",
        lead="Enter this code where you asked for it.",
        main=(f'<div style="font:600 32px/40px {_MONO};letter-spacing:8px;color:#111317;'
              'background:#f1f4f9;border-radius:8px;padding:16px 12px 16px 20px;text-align:center;">'
              f"{html.escape(code)}</div>"
              f'<p style="margin:24px 0 12px;font:400 15px/22px {_FONT};color:#4a5160;">'
              "Or continue in this browser:</p>" + _button("Continue to Sergo", href)),
        note=f"The code and the link work once, for {CODE_MINUTES} minutes.",
        footer="If you didn't ask for this, ignore this email.",
    ))

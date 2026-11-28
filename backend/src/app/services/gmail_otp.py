"""Read one-time passwords from Gmail over IMAP (App Password auth).

The mailbox is opened read-only and only recent messages from the given sender
are inspected; nothing is marked, moved or deleted.
"""

import asyncio
import email
import imaplib
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.header import decode_header, make_header
from email.message import Message
from email.utils import parseaddr, parsedate_to_datetime
from html import unescape

from app.brokers.base import system_ssl_context
from app.brokers.errors import BrokerConfigurationError, BrokerError
from app.logging import get_logger

log = get_logger(__name__)

IMAP_HOST = "imap.gmail.com"
OTP_NEAR_KEYWORD = re.compile(
    r"(?i)(?:otp|one[\s-]*time[\s-]*password|verification code|code)[^0-9]{0,60}(\d{4,8})"
)
SIX_DIGITS = re.compile(r"(?<!\d)(\d{6})(?!\d)")
CLOCK_SKEW = timedelta(seconds=60)


@dataclass(frozen=True)
class MailSummary:
    sender: str
    subject: str
    received_at: datetime


class GmailOtpReader:
    def __init__(self, address: str, app_password: str) -> None:
        self._address = address.strip()
        self._password = app_password.replace(" ", "")

    async def recent_from(
        self, sender_hint: str, days: int = 30, limit: int = 5
    ) -> list[MailSummary]:
        """Headers (no bodies) of the latest messages whose sender matches the hint."""
        return await asyncio.to_thread(self._recent_from, sender_hint, days, limit)

    async def latest_pdf(
        self, sender_hint: str, since: datetime, subject_hint: str = ""
    ) -> tuple[str, bytes, datetime] | None:
        """Newest PDF attachment (filename, bytes, received) from `sender_hint` after `since`."""
        return await asyncio.to_thread(self._latest_pdf, sender_hint, since, subject_hint)

    def _latest_pdf(
        self, sender_hint: str, since: datetime, subject_hint: str
    ) -> tuple[str, bytes, datetime] | None:
        conn = self._connect()
        try:
            for num in self._search(conn, sender_hint, since)[:10]:
                status, data = conn.fetch(num, "(BODY.PEEK[])")
                if status != "OK" or not data or not isinstance(data[0], tuple):
                    continue
                msg = email.message_from_bytes(data[0][1])
                received = _received(msg)
                if received is None or received < since - CLOCK_SKEW:
                    continue
                if subject_hint.lower() not in _header(msg.get("Subject", "")).lower():
                    continue
                for part in msg.walk():
                    filename = part.get_filename() or ""
                    payload = part.get_payload(decode=True)
                    if filename.lower().endswith(".pdf") and isinstance(payload, bytes):
                        return filename, payload, received
            return None
        finally:
            _logout(conn)

    async def wait_for_otp(
        self, sender_hint: str, since: datetime, timeout_s: float = 90, poll_s: float = 4
    ) -> str:
        """Poll until an email from `sender_hint` received after `since` contains an OTP."""
        deadline = asyncio.get_running_loop().time() + timeout_s
        while True:
            otp = await asyncio.to_thread(self._find_otp, sender_hint, since)
            if otp:
                log.info("gmail_otp.found", sender=sender_hint)
                return otp
            if asyncio.get_running_loop().time() >= deadline:
                raise BrokerError(
                    f"No OTP email from '{sender_hint}' arrived within {int(timeout_s)}s."
                )
            await asyncio.sleep(poll_s)

    def _connect(self) -> imaplib.IMAP4_SSL:
        try:
            conn = imaplib.IMAP4_SSL(IMAP_HOST, ssl_context=system_ssl_context(), timeout=30)
            conn.login(self._address, self._password)
        except imaplib.IMAP4.error as exc:
            raise BrokerConfigurationError(
                "Gmail rejected the address or App Password."
            ) from exc
        except OSError as exc:
            raise BrokerError(f"Could not reach Gmail ({exc.__class__.__name__}).") from exc
        conn.select("INBOX", readonly=True)
        return conn

    def _search(self, conn: imaplib.IMAP4_SSL, sender_hint: str, since: datetime) -> list[str]:
        day = since.astimezone(UTC).strftime("%d-%b-%Y")
        status, data = conn.search(None, "FROM", f'"{sender_hint}"', "SINCE", day)
        if status != "OK" or not data or not data[0]:
            return []
        return [n.decode() for n in reversed(data[0].split())]  # newest first

    def _recent_from(self, sender_hint: str, days: int, limit: int) -> list[MailSummary]:
        conn = self._connect()
        try:
            since = datetime.now(UTC) - timedelta(days=days)
            out: list[MailSummary] = []
            for num in self._search(conn, sender_hint, since)[:limit]:
                status, data = conn.fetch(num, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)])")
                if status != "OK" or not data or not isinstance(data[0], tuple):
                    continue
                msg = email.message_from_bytes(data[0][1])
                out.append(
                    MailSummary(
                        sender=parseaddr(msg.get("From", ""))[1],
                        subject=_header(msg.get("Subject", "")),
                        received_at=_received(msg) or since,
                    )
                )
            return out
        finally:
            _logout(conn)

    def _find_otp(self, sender_hint: str, since: datetime) -> str | None:
        conn = self._connect()
        try:
            for num in self._search(conn, sender_hint, since)[:10]:
                status, data = conn.fetch(num, "(BODY.PEEK[])")
                if status != "OK" or not data or not isinstance(data[0], tuple):
                    continue
                msg = email.message_from_bytes(data[0][1])
                received = _received(msg)
                if received is None or received < since - CLOCK_SKEW:
                    continue
                otp = extract_otp(f"{_header(msg.get('Subject', ''))}\n{_body_text(msg)}")
                if otp:
                    return otp
            return None
        finally:
            _logout(conn)


def extract_otp(text: str) -> str | None:
    match = OTP_NEAR_KEYWORD.search(text)
    if match:
        return match.group(1)
    match = SIX_DIGITS.search(text)
    return match.group(1) if match else None


def _body_text(msg: Message) -> str:
    parts: list[str] = []
    for part in msg.walk() if msg.is_multipart() else [msg]:
        ctype = part.get_content_type()
        if ctype not in ("text/plain", "text/html"):
            continue
        payload = part.get_payload(decode=True)
        if not isinstance(payload, bytes):
            continue
        text = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
        if ctype == "text/html":
            text = re.sub(r"(?is)<(style|script).*?</\1>", " ", text)
            text = unescape(re.sub(r"<[^>]+>", " ", text))
        parts.append(text)
    return re.sub(r"\s+", " ", " ".join(parts))


def _header(value: str) -> str:
    try:
        return str(make_header(decode_header(value)))
    except Exception:
        return value


def _received(msg: Message) -> datetime | None:
    try:
        parsed = parsedate_to_datetime(msg.get("Date", ""))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _logout(conn: imaplib.IMAP4_SSL) -> None:
    try:
        conn.logout()
    except Exception:  # noqa: S110 - best effort
        pass

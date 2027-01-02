"""Read incoming e-invoices out of a mailbox into the stage 2 intake.

The mailbox is a feeder, not a second inbox: every attachment goes through
``incoming_documents.import_document`` — the same call the upload route makes —
so storage, digest-based deduplication and assignment behave identically to a
file that was dragged into the page.

Only the standard library talks to the server (``imaplib`` + ``email``), and it
does so in a worker thread, because ``imaplib`` is blocking. Messages are read
with ``BODY.PEEK[]`` and flagged ``\\Seen`` only after their attachments were
filed, so a failed run leaves the mail where the next run finds it again. What
was handled is remembered per mailbox and message key, which keeps a repeated
run from producing a second document even when the flag was never set.
"""

from __future__ import annotations

import asyncio
import email
import imaplib
import logging
import re
import ssl
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.header import decode_header, make_header
from email.message import Message
from email.utils import parsedate_to_datetime
from typing import Literal, cast

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core import database
from backend.app.models.incoming_mail import IncomingMailMessage, IncomingMailState
from backend.app.models.settings import Settings
from backend.app.services.incoming_documents import MAX_CONTAINER_BYTES, IncomingDocumentError, import_document
from backend.app.services.secret_fields import decrypt_setting_value

logger = logging.getLogger(__name__)

SETTING_PREFIX = "incoming_mail_"
MailSecurity = Literal["ssl", "starttls", "none"]
SECURITY_MODES: tuple[MailSecurity, ...] = ("ssl", "starttls", "none")
DEFAULT_PORT: dict[MailSecurity, int] = {"ssl": 993, "starttls": 143, "none": 143}
IMAP_TIMEOUT_SECONDS = 30

# A run is bounded in every direction: an overflowing mailbox must not turn one
# tick into an unbounded job, and one broken mail must not stop the others.
MAX_MESSAGES_PER_RUN = 25
# A whole folder of unread mail is scanned, but not without a ceiling: the search
# result is a protocol payload and must not grow the run without bound.
MAX_UNSEEN_UIDS = 500
MAX_ATTACHMENTS_PER_MESSAGE = 20
MAX_MESSAGE_BYTES = 2 * MAX_CONTAINER_BYTES
MAX_CONSECUTIVE_ERRORS = 3
TICK_SECONDS = 60

ACCEPTED_SUFFIXES = (".xml", ".pdf")
ACCEPTED_CONTENT_TYPES = frozenset(
    {
        "application/xml",
        "text/xml",
        "application/pdf",
        "application/octet-stream",
    }
)
_UNSAFE_FILENAME = re.compile(r"[\\/\x00-\x1f]")

STATE_ROW_ID = 1


class IncomingMailError(RuntimeError):
    """A failure that is reported with a stable code instead of a traceback."""

    def __init__(self, code: str, message: str | None = None):
        self.code = code
        super().__init__(message or code)


@dataclass(frozen=True, slots=True)
class MailboxSettings:
    """Everything one fetch run needs, read from the settings table."""

    enabled: bool
    host: str
    port: int
    security: MailSecurity
    username: str
    password: str
    folder: str
    interval_minutes: int

    @property
    def mailbox(self) -> str:
        """Names the mailbox, so remembered messages cannot leak between them."""
        return f"{self.username}@{self.host}:{self.port}/{self.folder}"

    @property
    def usable(self) -> bool:
        """Whether a run could connect at all; an incomplete setup does nothing."""
        return bool(self.host and self.username and self.password)


@dataclass(frozen=True, slots=True)
class MailAttachment:
    filename: str
    content_type: str
    payload: bytes


@dataclass(frozen=True, slots=True)
class FetchedMessage:
    """One mail with the attachments worth filing and the ones refused."""

    uid: str
    message_key: str
    message_id: str | None
    subject: str | None
    sender: str | None
    sent_at: datetime | None
    attachments: tuple[MailAttachment, ...]
    refused: tuple[dict, ...]


def _bounded_int(value: str | None, default: int, minimum: int, maximum: int) -> int:
    try:
        parsed = int(str(value).strip())
    except (TypeError, ValueError):
        return default
    return min(max(parsed, minimum), maximum)


def _bounded_text(value: str | None, default: str) -> str:
    cleaned = (value or "").strip()
    return cleaned or default


def incomplete_configuration(values: dict) -> list[str]:
    """Name in plain words what the mailbox intake still needs to be enabled.

    Called by the settings update before anything is written, so an enabled
    switch without a usable mailbox cannot reach the scheduler.
    """
    missing: list[str] = []
    if not str(values.get("incoming_mail_host") or "").strip():
        missing.append("a server host")
    if not str(values.get("incoming_mail_username") or "").strip():
        missing.append("a user name")
    if not str(values.get("incoming_mail_password") or "").strip():
        missing.append("a password")
    return missing


async def read_settings(db: AsyncSession) -> MailboxSettings:
    """Read the mailbox configuration from the settings table.

    The password is decrypted here and nowhere else; no caller logs this object.
    """
    rows = await db.execute(select(Settings.key, Settings.value).where(Settings.key.startswith(SETTING_PREFIX)))
    stored = {key: decrypt_setting_value(key, value) for key, value in rows.tuples().all()}
    requested = (stored.get("incoming_mail_security") or "ssl").strip()
    security = cast(MailSecurity, requested if requested in SECURITY_MODES else "ssl")
    return MailboxSettings(
        enabled=(stored.get("incoming_mail_enabled") or "").strip().lower() == "true",
        host=(stored.get("incoming_mail_host") or "").strip(),
        port=_bounded_int(stored.get("incoming_mail_port"), DEFAULT_PORT[security], 1, 65535),
        security=security,
        username=(stored.get("incoming_mail_username") or "").strip(),
        password=stored.get("incoming_mail_password") or "",
        folder=_bounded_text(stored.get("incoming_mail_folder"), "INBOX"),
        interval_minutes=_bounded_int(stored.get("incoming_mail_interval_minutes"), 15, 1, 1440),
    )


def open_mailbox(settings: MailboxSettings) -> imaplib.IMAP4:
    """Open and authenticate one IMAP connection.

    Kept as a module-level function on purpose: the tests replace it with a fake
    client, so no test ever needs a server.
    """
    if settings.security == "ssl":
        # imaplib defaults to an unverified context, which would let anyone who
        # can intercept the connection collect the mailbox credentials.
        client: imaplib.IMAP4 = imaplib.IMAP4_SSL(
            settings.host,
            settings.port,
            ssl_context=ssl.create_default_context(),
            timeout=IMAP_TIMEOUT_SECONDS,
        )
    else:
        client = imaplib.IMAP4(settings.host, settings.port, timeout=IMAP_TIMEOUT_SECONDS)
        if settings.security == "starttls":
            client.starttls(ssl_context=ssl.create_default_context())
    client.login(settings.username, settings.password)
    return client


def _imap_string(value: str) -> str:
    """Quote a mailbox name the way IMAP expects it.

    ``imaplib`` passes the argument through unchanged, so a folder such as
    ``Incoming Invoices`` would arrive as two arguments instead of one.
    """
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _select(client: imaplib.IMAP4, folder: str) -> str:
    """Open the folder and return its UIDVALIDITY.

    UIDs are only unique inside one UIDVALIDITY, so the value travels with the
    message identity; a recreated folder restarts them.
    """
    status, _ = client.select(_imap_string(folder))
    if status != "OK":
        raise IncomingMailError(
            "INCOMING_MAIL_FOLDER_UNAVAILABLE",
            f"The mailbox folder {folder!r} cannot be opened",
        )
    _, raw = client.response("UIDVALIDITY")
    token = raw[0] if raw else b""
    if isinstance(token, (bytes, bytearray)):
        token = token.decode("ascii", "replace")
    return str(token or "0").strip() or "0"


def _logout(client: imaplib.IMAP4) -> None:
    """Close the connection without letting a protocol error mask the real one."""
    try:
        client.logout()
    except Exception:  # noqa: BLE001 — a failed goodbye is not a failed run
        logger.debug("Mailbox logout failed; the connection is dropped anyway")


def _search_unseen(client: imaplib.IMAP4) -> list[str]:
    """Every unseen UID, not just the first slice.

    The per-run ceiling applies to messages that still need filing, so it is
    decided after the recorded ones were recognised; capping here would pin the
    intake to the same handled messages whenever flagging a message fails.
    """
    status, data = client.uid("search", "UNSEEN")
    if status != "OK":
        raise IncomingMailError("INCOMING_MAIL_SEARCH_FAILED", "The mailbox refused the search")
    tokens = data[0].split() if data and isinstance(data[0], (bytes, bytearray)) else []
    return [token.decode("ascii", "replace") for token in tokens if token][:MAX_UNSEEN_UIDS]


def _message_size(client: imaplib.IMAP4, uid: str) -> int | None:
    """Ask for the size before the body, so an oversized mail is never loaded.

    ``RFC822.SIZE`` carries no literal, so the number sits in the response line
    itself; both halves of the tuple are searched because servers vary in which
    part they quote.
    """
    status, data = client.uid("fetch", uid, "(RFC822.SIZE)")
    if status != "OK":
        raise IncomingMailError("INCOMING_MAIL_FETCH_FAILED", f"Message {uid} cannot be read")
    for item in data or ():
        if not isinstance(item, tuple):
            continue
        for part in item:
            if not isinstance(part, (bytes, bytearray)):
                continue
            match = re.search(rb"RFC822\.SIZE (\d+)", bytes(part))
            if match:
                return int(match.group(1))
    return None


def _message_id_header(client: imaplib.IMAP4, uid: str) -> str:
    """Read only the Message-ID, which is what decides whether we need the body."""
    status, data = client.uid("fetch", uid, "(BODY.PEEK[HEADER.FIELDS (MESSAGE-ID)])")
    if status != "OK":
        raise IncomingMailError("INCOMING_MAIL_FETCH_FAILED", f"Message {uid} cannot be read")
    for item in data or ():
        if not isinstance(item, tuple) or len(item) < 2 or not isinstance(item[1], (bytes, bytearray)):
            continue
        header = email.message_from_bytes(bytes(item[1]))
        value = _header(header, "Message-ID")
        if value:
            return value[:512]
    return ""


def _fetch_raw(client: imaplib.IMAP4, uid: str) -> bytes | None:
    """Read one message without flagging it, so a failed run can retry it."""
    status, data = client.uid("fetch", uid, "(BODY.PEEK[])")
    if status != "OK":
        raise IncomingMailError("INCOMING_MAIL_FETCH_FAILED", f"Message {uid} cannot be read")
    for item in data or ():
        if isinstance(item, tuple) and len(item) >= 2 and isinstance(item[1], (bytes, bytearray)):
            return bytes(item[1])
    return None


def _header(message: Message, name: str) -> str | None:
    raw = message.get(name)
    if not raw:
        return None
    try:
        value = str(make_header(decode_header(str(raw)))).strip()
    except (UnicodeDecodeError, LookupError):
        value = str(raw).strip()
    return value or None


def _sent_at(message: Message) -> datetime | None:
    raw = message.get("Date")
    if not raw:
        return None
    try:
        parsed = parsedate_to_datetime(str(raw))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _safe_filename(name: str) -> str:
    """Keep the name a file may be stored under, never a path."""
    cleaned = _UNSAFE_FILENAME.sub("_", name).strip()
    return cleaned[:255] or "anhang"


def _accepted(name: str, content_type: str) -> bool:
    return name.lower().endswith(ACCEPTED_SUFFIXES) or content_type in ACCEPTED_CONTENT_TYPES


def _part_bytes(part: Message) -> bytes:
    """Read one attachment as bytes without trusting its transfer encoding.

    A part carries whatever the sender claimed. Anything that is not actual
    bytes fails closed into an empty payload, which the intake then refuses with
    a reason instead of dropping the mail.
    """
    try:
        decoded = part.get_payload(decode=True)
    except (AssertionError, TypeError, ValueError):
        return b""
    return bytes(decoded) if isinstance(decoded, (bytes, bytearray)) else b""


def _parts(message: Message) -> tuple[list[MailAttachment], list[dict]]:
    """Split a message into fileable attachments and refused ones with a reason."""
    accepted: list[MailAttachment] = []
    refused: list[dict] = []
    for part in message.walk():
        if part.get_content_maintype() == "multipart":
            continue
        name = part.get_filename()
        if not name:
            continue
        filename = _safe_filename(name)
        content_type = part.get_content_type()
        if len(accepted) >= MAX_ATTACHMENTS_PER_MESSAGE:
            refused.append(
                {
                    "filename": filename,
                    "status": "refused",
                    "code": "INCOMING_MAIL_ATTACHMENT_LIMIT",
                    "message": f"A message may carry at most {MAX_ATTACHMENTS_PER_MESSAGE} attachments",
                }
            )
            continue
        if not _accepted(name, content_type):
            refused.append(
                {
                    "filename": filename,
                    "status": "refused",
                    "code": "INCOMING_MAIL_ATTACHMENT_TYPE_UNSUPPORTED",
                    "message": f"Only XML e-invoices and ZUGFeRD PDFs are taken, not {content_type}",
                }
            )
            continue
        decoded = _part_bytes(part)
        payload = decoded
        if len(payload) > MAX_CONTAINER_BYTES:
            refused.append(
                {
                    "filename": filename,
                    "status": "refused",
                    "code": "INCOMING_MAIL_ATTACHMENT_TOO_LARGE",
                    "message": f"The attachment exceeds the {MAX_CONTAINER_BYTES}-byte limit",
                }
            )
            continue
        accepted.append(MailAttachment(filename=filename, content_type=content_type, payload=payload))
    return accepted, refused


def _uid_key(uidvalidity: str, uid: str) -> str:
    """Identity for a message without a Message-ID.

    UIDs are reused once the folder's UIDVALIDITY changes (restore, recreation),
    so the value has to be part of the key or a new invoice inherits the record
    of an older one and is skipped without being filed.
    """
    return f"uid:{uidvalidity}:{uid}"[:512]


def _read_message(client: imaplib.IMAP4, uid: str, uidvalidity: str) -> FetchedMessage | None:
    size = _message_size(client, uid)
    if size is not None and size > MAX_MESSAGE_BYTES:
        return _oversized_message(uid, uidvalidity)
    raw = _fetch_raw(client, uid)
    if raw is None:
        return None
    if len(raw) > MAX_MESSAGE_BYTES:
        return _oversized_message(uid, uidvalidity)
    message = email.message_from_bytes(raw)
    accepted, refused = _parts(message)
    message_id = _header(message, "Message-ID")
    return FetchedMessage(
        uid=uid,
        message_key=(message_id or _uid_key(uidvalidity, uid))[:512],
        message_id=message_id[:512] if message_id else None,
        subject=(_header(message, "Subject") or "")[:500] or None,
        sender=(_header(message, "From") or "")[:500] or None,
        sent_at=_sent_at(message),
        attachments=tuple(accepted),
        refused=tuple(refused),
    )


def _oversized_message(uid: str, uidvalidity: str) -> FetchedMessage:
    """A message over the limit is recorded as refused, not downloaded."""
    return FetchedMessage(
        uid=uid,
        message_key=_uid_key(uidvalidity, uid),
        message_id=None,
        subject=None,
        sender=None,
        sent_at=None,
        attachments=(),
        refused=(
            {
                "filename": None,
                "status": "refused",
                "code": "INCOMING_MAIL_MESSAGE_TOO_LARGE",
                "message": f"The message exceeds the {MAX_MESSAGE_BYTES}-byte limit",
            },
        ),
    )


def fetch_messages(
    settings: MailboxSettings, recorded: frozenset[str] = frozenset()
) -> tuple[list[FetchedMessage], list[str]]:
    r"""Read the unseen messages that still need filing. Blocking; runs in a thread.

    ``recorded`` holds the message keys this mailbox already handled. They are
    skipped on the Message-ID header alone, before any body is downloaded, so
    the per-run ceiling counts messages that actually need work instead of
    pinning the intake to a batch it already filed.

    The second return value names the already recorded UIDs, so the caller can
    flag them again; that is how a mailbox whose flag store failed empties.
    """
    client = open_mailbox(settings)
    try:
        uidvalidity = _select(client, settings.folder)
        messages: list[FetchedMessage] = []
        recorded_uids: list[str] = []
        for uid in _search_unseen(client):
            if len(messages) >= MAX_MESSAGES_PER_RUN:
                break
            try:
                message_id = _message_id_header(client, uid)
                if message_id and message_id in recorded:
                    recorded_uids.append(uid)
                    continue
                # The size is asked for before the body: an oversized mail is
                # recorded as refused instead of being downloaded.
                size = _message_size(client, uid)
                if size is not None and size > MAX_MESSAGE_BYTES:
                    messages.append(_oversized_message(uid, uidvalidity))
                    continue
                message = _read_message(client, uid, uidvalidity)
            except IncomingMailError:
                # One unreadable message must not stop the batch around it.
                logger.warning("Mailbox message %s could not be read; it stays for the next run", uid)
                continue
            except (imaplib.IMAP4.error, OSError) as error:
                logger.warning(
                    "Mailbox message %s failed on %s; it stays for the next run",
                    uid,
                    type(error).__name__,
                )
                continue
            if message is not None:
                messages.append(message)
        return messages, recorded_uids
    finally:
        _logout(client)


def mark_seen(settings: MailboxSettings, uids: list[str]) -> None:
    """Flag handled messages as read. Blocking; runs in a thread."""
    if not uids:
        return
    client = open_mailbox(settings)
    try:
        _select(client, settings.folder)
        for uid in uids:
            client.uid("store", uid, "+FLAGS", "(\\Seen)")
    finally:
        _logout(client)


def check_connection(settings: MailboxSettings) -> dict:
    """Open the mailbox and name what went wrong, without filing anything."""
    try:
        client = open_mailbox(settings)
    except imaplib.IMAP4.error as error:
        return {"ok": False, "code": "INCOMING_MAIL_AUTH_FAILED", "message": str(error)[:300]}
    except (OSError, ssl.SSLError) as error:
        return {
            "ok": False,
            "code": "INCOMING_MAIL_UNREACHABLE",
            "message": f"{type(error).__name__}: {error}"[:300],
        }
    except Exception as error:  # noqa: BLE001 — the test button reports, never raises
        return {"ok": False, "code": "INCOMING_MAIL_FAILED", "message": type(error).__name__}
    try:
        _select(client, settings.folder)
    except IncomingMailError as error:
        return {"ok": False, "code": error.code, "message": str(error)[:300]}
    finally:
        _logout(client)
    return {"ok": True, "code": None, "message": None}


async def _recorded_keys(db: AsyncSession, mailbox: str) -> frozenset[str]:
    """Every message key this mailbox already handled, as one set.

    Read once per run so the fetch can skip known messages on the header alone
    instead of downloading a body it will throw away.
    """
    rows = await db.execute(select(IncomingMailMessage.message_key).where(IncomingMailMessage.mailbox == mailbox))
    return frozenset(rows.scalars().all())


async def _recall(db: AsyncSession, mailbox: str, message_key: str) -> IncomingMailMessage | None:
    return await db.scalar(
        select(IncomingMailMessage).where(
            IncomingMailMessage.mailbox == mailbox,
            IncomingMailMessage.message_key == message_key,
        )
    )


async def _file_attachment(
    db: AsyncSession,
    message: FetchedMessage,
    attachment: MailAttachment,
    *,
    actor_id: int | None,
) -> dict:
    """File one attachment through the intake and describe the outcome."""
    try:
        document, created = await import_document(
            db,
            content=attachment.payload,
            filename=attachment.filename,
            content_type=attachment.content_type,
            actor_id=actor_id,
            correlation_id=f"mail:{message.message_key}"[:128],
        )
        await db.commit()
    except IncomingDocumentError as error:
        await db.rollback()
        return {
            "filename": attachment.filename,
            "status": "refused",
            "code": error.code,
            "message": str(error)[:500],
        }
    return {
        "filename": attachment.filename,
        "status": "imported" if created else "existing",
        "code": None,
        "document_id": document.id,
    }


async def _file_message(
    db: AsyncSession, settings: MailboxSettings, message: FetchedMessage, *, actor_id: int | None
) -> IncomingMailMessage:
    """File every attachment of one mail and remember the message."""
    outcomes = [dict(entry) for entry in message.refused]
    document_ids: list[int] = []
    for attachment in message.attachments:
        outcome = await _file_attachment(db, message, attachment, actor_id=actor_id)
        outcomes.append(outcome)
        document_id = outcome.get("document_id")
        if isinstance(document_id, int):
            document_ids.append(document_id)
    record = IncomingMailMessage(
        mailbox=settings.mailbox,
        message_key=message.message_key,
        uid=message.uid,
        message_id=message.message_id,
        subject=message.subject,
        sender=message.sender,
        sent_at=message.sent_at,
        document_ids=document_ids,
        attachments=outcomes,
        status="imported" if document_ids else "refused",
    )
    db.add(record)
    try:
        await db.commit()
    except IntegrityError:
        # A parallel run filed the same message first; its documents are the ones
        # that count, so the loser reads the winner instead of failing.
        await db.rollback()
        winner = await _recall(db, settings.mailbox, message.message_key)
        if winner is None:
            raise IncomingMailError("INCOMING_MAIL_CONFLICT", "The message could not be recorded") from None
        return winner
    return record


def _new_report(trigger: str) -> dict:
    return {
        "trigger": trigger,
        "status": "ok",
        "error": None,
        "messages_read": 0,
        "messages_filed": 0,
        "messages_skipped": 0,
        "documents_imported": 0,
        "documents_existing": 0,
        "attachments_refused": 0,
        "messages": [],
    }


def _count(report: dict, record: IncomingMailMessage) -> None:
    report["messages_filed"] += 1
    for outcome in record.attachments:
        if outcome.get("status") == "imported":
            report["documents_imported"] += 1
        elif outcome.get("status") == "existing":
            report["documents_existing"] += 1
        elif outcome.get("status") == "refused":
            report["attachments_refused"] += 1
    report["messages"].append(
        {
            "message_key": record.message_key,
            "subject": record.subject,
            "status": record.status,
            "document_ids": record.document_ids,
            "attachments": record.attachments,
        }
    )


async def store_state(db: AsyncSession, *, status: str, error: str | None, result: dict) -> None:
    """Keep the newest run only: the question is what the last attempt found."""
    state = await db.get(IncomingMailState, STATE_ROW_ID)
    if state is None:
        state = IncomingMailState(id=STATE_ROW_ID)
        db.add(state)
    state.last_run_at = datetime.now(timezone.utc)
    state.last_status = status
    state.last_error = error[:500] if error else None
    state.last_result = result
    await db.commit()


async def read_state(db: AsyncSession) -> dict:
    """Describe the last run for the settings card and the intake page."""
    state = await db.get(IncomingMailState, STATE_ROW_ID)
    if state is None:
        return {"last_run_at": None, "last_status": "never", "last_error": None, "last_result": None}
    return {
        "last_run_at": state.last_run_at,
        "last_status": state.last_status,
        "last_error": state.last_error,
        "last_result": state.last_result,
    }


async def run_once(db: AsyncSession, *, trigger: str, actor_id: int | None) -> dict:
    """One fetch run: read the mailbox, file what belongs in the intake, report."""
    settings = await read_settings(db)
    report = _new_report(trigger)
    if not settings.enabled or not settings.usable:
        report["status"] = "disabled"
        return report

    recorded = await _recorded_keys(db, settings.mailbox)
    try:
        fetched, recorded_uids = await asyncio.to_thread(fetch_messages, settings, recorded)
    except IncomingMailError as error:
        report["status"] = "error"
        report["error"] = f"{error.code}: {error}"
        await store_state(db, status="error", error=report["error"], result=report)
        return report
    except Exception as error:  # noqa: BLE001 — a dead server must not kill the loop
        report["status"] = "error"
        report["error"] = f"INCOMING_MAIL_FAILED: {type(error).__name__}"
        logger.warning("Mailbox intake could not read %s (%s)", settings.host, type(error).__name__, exc_info=True)
        await store_state(db, status="error", error=report["error"], result=report)
        return report

    report["messages_read"] = len(fetched)
    # Messages this mailbox filed on an earlier run are flagged again here: their
    # flag never stuck, and the fetch already skipped them on the header alone.
    handled: list[str] = list(recorded_uids)
    report["messages_skipped"] += len(recorded_uids)
    failures = 0
    for message in fetched:
        if await _recall(db, settings.mailbox, message.message_key) is not None:
            handled.append(message.uid)
            report["messages_skipped"] += 1
            continue
        try:
            record = await _file_message(db, settings, message, actor_id=actor_id)
        except Exception as error:  # noqa: BLE001 — one broken mail, not a broken run
            await db.rollback()
            failures += 1
            report["messages"].append(
                {
                    "message_key": message.message_key,
                    "subject": message.subject,
                    "status": "failed",
                    "error": type(error).__name__,
                }
            )
            if failures >= MAX_CONSECUTIVE_ERRORS:
                report["status"] = "error"
                report["error"] = f"INCOMING_MAIL_ABORTED: {failures} messages could not be filed"
                break
            continue
        handled.append(message.uid)
        _count(report, record)

    if handled:
        try:
            await asyncio.to_thread(mark_seen, settings, handled)
        except Exception as error:  # noqa: BLE001 — unfiled mail is simply retried
            report["error"] = f"INCOMING_MAIL_NOT_MARKED: {type(error).__name__}"
            if report["status"] == "ok":
                report["status"] = "partial"
    await store_state(db, status=report["status"], error=report["error"], result=report)
    return report


run_lock = asyncio.Lock()


async def guarded_run(db: AsyncSession, *, trigger: str, actor_id: int | None) -> dict:
    """Serialize runs: two overlapping readers would flag the same mail twice."""
    async with run_lock:
        return await run_once(db, trigger=trigger, actor_id=actor_id)


async def run_if_due() -> None:
    """Schedule a run when the interval since the last one has passed."""
    async with database.async_session() as db:
        settings = await read_settings(db)
        if not settings.enabled or not settings.usable:
            return
        state = await db.get(IncomingMailState, STATE_ROW_ID)
        if state is not None and state.last_run_at is not None:
            last = state.last_run_at
            if last.tzinfo is None:
                last = last.replace(tzinfo=timezone.utc)
            if datetime.now(timezone.utc) < last + timedelta(minutes=settings.interval_minutes):
                return
        await guarded_run(db, trigger="schedule", actor_id=None)


class IncomingMailScheduler:
    """The background tick that makes the configured interval mean something."""

    def __init__(self) -> None:
        self._task: asyncio.Task | None = None

    async def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        task = self._task
        self._task = None
        if task is None:
            return
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    async def _run(self) -> None:
        while True:
            try:
                await run_if_due()
            except asyncio.CancelledError:
                raise
            except Exception as error:  # noqa: BLE001 — the tick must never die
                logger.warning("Mailbox intake tick failed (%s)", type(error).__name__)
            await asyncio.sleep(TICK_SECONDS)


incoming_mail_scheduler = IncomingMailScheduler()


__all__ = [
    "ACCEPTED_CONTENT_TYPES",
    "ACCEPTED_SUFFIXES",
    "MAX_MESSAGES_PER_RUN",
    "IncomingMailError",
    "IncomingMailScheduler",
    "MailboxSettings",
    "check_connection",
    "guarded_run",
    "incoming_mail_scheduler",
    "read_settings",
    "read_state",
    "run_once",
]

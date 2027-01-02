"""The mailbox intake files mail attachments into the stage 2 intake.

Every test replaces the IMAP client with a fake, so nothing here talks to a
server: the point is what a run does with the messages it reads.
"""

from __future__ import annotations

import email
import ssl
from email.message import EmailMessage
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import func, select

from backend.app.core.auth import create_access_token
from backend.app.models.group import Group
from backend.app.models.incoming_document import IncomingDocument
from backend.app.models.incoming_mail import IncomingMailMessage
from backend.app.models.settings import Settings
from backend.app.models.user import User
from backend.app.services import incoming_mail

BASE = "/api/v1/incoming-documents/mail"
FIXTURE = Path(__file__).parents[1] / "fixtures" / "einvoice" / "expected" / "xrechnung-ubl-invoice.xml"


def _fixture_xml() -> bytes:
    return FIXTURE.read_bytes()


def _mail(attachments: list[tuple[str, str, bytes]], *, message_id: str = "<re-1@example.test>") -> bytes:
    """Build one mail with file attachments the way a supplier would send it."""
    message = EmailMessage()
    message["From"] = "Muster & Soehne GmbH <rechnung@example.test>"
    message["To"] = "belege@example.test"
    message["Subject"] = "Rechnung RE-2026-0001"
    message["Message-ID"] = message_id
    message["Date"] = "Mon, 05 Jan 2026 10:00:00 +0100"
    message.set_content("Der Beleg liegt im Anhang.")
    for filename, subtype, payload in attachments:
        message.add_attachment(payload, maintype="application", subtype=subtype, filename=filename)
    return message.as_bytes()


def _text(uid: object) -> str:
    """UIDs arrive as text and are stored as text, whichever form a test passes."""
    if isinstance(uid, (bytes, bytearray)):
        return bytes(uid).decode("ascii", "replace")
    return str(uid)


class FakeMailbox:
    """Answers like ``imaplib`` without opening a socket.

    UIDs travel as text on the service side, so the fake keys its messages by
    the same text and keeps ``seen`` readable in the tests.
    """

    def __init__(
        self,
        messages: dict[str, bytes] | None = None,
        *,
        search_status: str = "OK",
        store_status: str = "OK",
        fetch_error_uids: frozenset[str] = frozenset(),
        sizes: dict[str, int] | None = None,
    ):
        self.messages = {_text(uid): raw for uid, raw in (messages or {}).items()}
        self.search_status = search_status
        self.store_status = store_status
        self.fetch_error_uids = frozenset(_text(uid) for uid in fetch_error_uids)
        self.sizes = {_text(uid): size for uid, size in (sizes or {}).items()}
        self.seen: list[str] = []
        self.folders: list[str] = []
        self.bodies: list[str] = []
        self.closed = False

    def select(self, folder, readonly=False):
        self.folders.append(folder)
        return "OK", [b"1"]

    def response(self, code):
        if code == "UIDVALIDITY":
            return "UIDVALIDITY", [b"7"]
        raise AssertionError(f"unexpected IMAP response {code!r}")

    def uid(self, command, *args):
        if command == "search":
            return self.search_status, [" ".join(self.messages).encode()]
        if command == "fetch":
            uid = _text(args[0])
            if uid in self.fetch_error_uids:
                return "NO", [None]
            raw = self.messages[uid]
            wanted = args[1]
            if isinstance(wanted, bytes):
                wanted = wanted.decode("ascii", "replace")
            if "RFC822.SIZE" in wanted:
                size = self.sizes.get(uid, len(raw))
                return "OK", [(b"1 (RFC822.SIZE " + str(size).encode() + b")", b")")]
            if "HEADER.FIELDS" in wanted:
                # Only the header is sent, as the real server would.
                message = email.message_from_bytes(raw)
                header = f"Message-ID: {message['Message-ID']}\r\n\r\n".encode()
                return "OK", [(b"1 (BODY[HEADER.FIELDS (MESSAGE-ID)] {" + str(len(header)).encode() + b"}", header)]
            self.bodies.append(uid)
            return "OK", [(b"1 (UID " + uid.encode() + b" BODY[] {" + str(len(raw)).encode() + b"}", raw), b")"]
        if command == "store":
            if self.store_status == "OK":
                self.seen.append(_text(args[0]))
            return self.store_status, [b""]
        raise AssertionError(f"unexpected IMAP command {command!r}")

    def logout(self):
        self.closed = True


def _use(monkeypatch, mailbox: FakeMailbox) -> FakeMailbox:
    """Point the service at a fake mailbox, so no test ever opens a connection."""
    monkeypatch.setattr(incoming_mail, "open_mailbox", lambda settings: mailbox)
    return mailbox


async def _configure(db_session, **values) -> None:
    defaults: dict[str, object] = {
        "enabled": "true",
        "host": "imap.example.test",
        "port": "993",
        "security": "ssl",
        "username": "belege@example.test",
        "password": "geheim",
        "folder": "INBOX",
        "interval_minutes": "15",
    }
    defaults.update(values)
    for key, value in defaults.items():
        db_session.add(Settings(key=f"incoming_mail_{key}", value=str(value)))
    await db_session.commit()


async def _headers(db_session, username: str, permissions: list[str], *, admin: bool = False) -> dict[str, str]:
    group = Group(name=f"{username}-mail", permissions=permissions)
    user = User(username=username, password_hash="unused", role="admin" if admin else "user")
    user.groups.append(group)
    db_session.add_all([group, user])
    await db_session.commit()
    return {"Authorization": f"Bearer {create_access_token(data={'sub': username})}"}


async def test_an_attachment_lands_in_the_existing_intake(db_session, monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    await _configure(db_session)
    mailbox = _use(monkeypatch, FakeMailbox({"11": _mail([("rechnung.xml", "xml", _fixture_xml())])}))

    report = await incoming_mail.run_once(db_session, trigger="manual", actor_id=None)

    assert report["status"] == "ok", report
    assert report["messages_read"] == 1
    assert report["documents_imported"] == 1
    document = await db_session.scalar(select(IncomingDocument))
    assert document.document_number == "RE-2026-0001"
    assert document.original_filename == "rechnung.xml"
    assert document.imported_by_id is None
    # Filed first, flagged afterwards: the flag is the last thing a run does.
    assert mailbox.seen == ["11"]
    assert mailbox.closed is True


async def test_a_second_run_does_not_file_the_same_mail_again(db_session, monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    await _configure(db_session)
    raw = _mail([("rechnung.xml", "xml", _fixture_xml())])
    _use(monkeypatch, FakeMailbox({"11": raw}))
    await incoming_mail.run_once(db_session, trigger="manual", actor_id=None)

    again = _use(monkeypatch, FakeMailbox({"11": raw}))
    report = await incoming_mail.run_once(db_session, trigger="schedule", actor_id=None)

    assert report["status"] == "ok", report
    assert report["messages_skipped"] == 1
    assert report["documents_imported"] == 0
    assert await db_session.scalar(select(func.count()).select_from(IncomingDocument)) == 1
    assert again.seen == ["11"]

    # The same invoice under a new Message-ID is still one document: the digest decides.
    third = _use(
        monkeypatch,
        FakeMailbox({"12": _mail([("kopie.xml", "xml", _fixture_xml())], message_id="<re-2@example.test>")}),
    )
    report = await incoming_mail.run_once(db_session, trigger="schedule", actor_id=None)
    assert report["documents_existing"] == 1
    assert await db_session.scalar(select(func.count()).select_from(IncomingDocument)) == 1
    assert third.seen == ["12"]


async def test_an_unsupported_attachment_is_noted_with_its_reason(db_session, monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    await _configure(db_session)
    _use(
        monkeypatch,
        FakeMailbox(
            {"21": _mail([("rechnung.zip", "zip", b"PK\x03\x04kein-beleg")], message_id="<zip-21@example.test>")}
        ),
    )
    report = await incoming_mail.run_once(db_session, trigger="manual", actor_id=None)

    assert report["status"] == "ok", report
    assert report["attachments_refused"] == 1
    assert await db_session.scalar(select(func.count()).select_from(IncomingDocument)) == 0
    record = await db_session.scalar(select(IncomingMailMessage))
    assert record.status == "refused"
    entry = record.attachments[0]
    assert entry["filename"] == "rechnung.zip"
    assert entry["code"] == "INCOMING_MAIL_ATTACHMENT_TYPE_UNSUPPORTED"
    assert "application/zip" in entry["message"]


async def test_an_unreadable_invoice_is_noted_with_the_validator_reason(db_session, monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    await _configure(db_session)
    _use(
        monkeypatch,
        FakeMailbox({"31": _mail([("beleg.pdf", "pdf", b"%PDF-1.7 kein-anhang")], message_id="<pdf-31@example.test>")}),
    )
    report = await incoming_mail.run_once(db_session, trigger="manual", actor_id=None)

    assert report["status"] == "ok", report
    assert report["attachments_refused"] == 1
    record = await db_session.scalar(select(IncomingMailMessage))
    # The reason comes from the intake itself: a PDF that carries no invoice is
    # noted on the record, never dropped.
    assert record.attachments[0]["status"] == "refused"
    assert record.attachments[0]["code"].startswith("INCOMING_DOCUMENT_")


async def test_a_failing_fetch_ends_the_run_cleanly(db_session, monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    await _configure(db_session)
    _use(monkeypatch, FakeMailbox({}, search_status="NO"))

    report = await incoming_mail.run_once(db_session, trigger="manual", actor_id=None)

    assert report["status"] == "error"
    assert report["error"].startswith("INCOMING_MAIL_SEARCH_FAILED")
    assert await db_session.scalar(select(func.count()).select_from(IncomingDocument)) == 0
    state = await incoming_mail.read_state(db_session)
    assert state["last_status"] == "error"
    assert state["last_run_at"] is not None


async def test_a_broken_mail_stops_the_run_after_the_limit(db_session, monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    await _configure(db_session)
    mails = {
        uid: _mail([("rechnung.xml", "xml", _fixture_xml())], message_id=f"<{uid.decode()}@example.test>")
        for uid in (b"41", b"42", b"43", b"44")
    }
    mailbox = _use(monkeypatch, FakeMailbox(mails))

    async def refuse(*args, **kwargs):
        raise RuntimeError("storage is gone")

    monkeypatch.setattr(incoming_mail, "import_document", refuse)
    report = await incoming_mail.run_once(db_session, trigger="manual", actor_id=None)

    assert report["status"] == "error"
    assert report["error"].startswith("INCOMING_MAIL_ABORTED")
    assert [entry["status"] for entry in report["messages"]] == ["failed"] * incoming_mail.MAX_CONSECUTIVE_ERRORS
    # Nothing was filed, so nothing is flagged: the next run finds the mail again.
    assert mailbox.seen == []
    assert await db_session.scalar(select(func.count()).select_from(IncomingMailMessage)) == 0


async def test_the_disabled_switch_never_touches_the_mailbox(db_session, monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    await _configure(db_session, enabled="false")

    def explode(settings):
        raise AssertionError("a disabled intake must not open a connection")

    monkeypatch.setattr(incoming_mail, "open_mailbox", explode)

    report = await incoming_mail.run_once(db_session, trigger="manual", actor_id=None)

    assert report["status"] == "disabled"
    assert await db_session.scalar(select(func.count()).select_from(IncomingMailMessage)) == 0


async def test_the_manual_run_files_what_the_mailbox_holds(db_session, async_client, monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    await _configure(db_session)
    _use(
        monkeypatch,
        FakeMailbox({"51": _mail([("rechnung.xml", "xml", _fixture_xml())], message_id="<manual-51@example.test>")}),
    )
    headers = await _headers(db_session, "mail-runner", ["incoming_documents:import", "settings:update"])

    response = await async_client.post(f"{BASE}/fetch", headers=headers)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["trigger"] == "manual"
    assert body["documents_imported"] == 1
    status_response = await async_client.get(f"{BASE}/status", headers=headers)
    assert status_response.status_code == 200
    assert status_response.json()["last_status"] == "ok"
    assert status_response.json()["password_set"] is True
    assert "geheim" not in status_response.text


async def test_the_manual_run_requires_the_settings_permission(db_session, async_client, monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    await _configure(db_session)
    _use(monkeypatch, FakeMailbox({}))
    headers = await _headers(db_session, "mail-outsider", ["incoming_documents:import"])

    with patch("backend.app.core.auth.is_auth_enabled", return_value=True):
        response = await async_client.post(f"{BASE}/fetch", headers=headers)

    assert response.status_code == 403


async def test_an_incomplete_mailbox_cannot_be_switched_on(async_client, db_session, monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    headers = await _headers(db_session, "mail-admin", ["settings:read", "settings:update"], admin=True)

    response = await async_client.put("/api/v1/settings/", json={"incoming_mail_enabled": True}, headers=headers)

    assert response.status_code == 400
    assert "server host" in response.json()["detail"]


async def test_an_unreadable_message_leaves_the_batch_intact(db_session, monkeypatch, tmp_path):
    """One broken message must not cost the run the messages around it."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    await _configure(db_session)
    mailbox = _use(
        monkeypatch,
        FakeMailbox(
            {
                "51": _mail([("defekt.xml", "xml", _fixture_xml())], message_id="<broken@example.test>"),
                "52": _mail([("rechnung.xml", "xml", _fixture_xml())], message_id="<fine@example.test>"),
            },
            fetch_error_uids=frozenset({"51"}),
        ),
    )

    report = await incoming_mail.run_once(db_session, trigger="manual", actor_id=None)

    assert report["status"] == "ok", report
    assert report["documents_imported"] == 1
    # Only the readable message is flagged; the broken one stays for the next run.
    assert mailbox.seen == ["52"]


async def test_the_run_ceiling_counts_messages_that_still_need_work(db_session, monkeypatch, tmp_path):
    r"""A batch whose \Seen flags never stuck must not pin the intake to itself."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    await _configure(db_session)
    mails = {
        str(uid): _mail([(f"rechnung-{uid}.xml", "xml", _fixture_xml())], message_id=f"<{uid}@example.test>")
        for uid in range(1, incoming_mail.MAX_MESSAGES_PER_RUN + 1)
    }
    # The mailbox never accepts the flag, so everything stays unseen.
    _use(monkeypatch, FakeMailbox(dict(mails), store_status="NO"))
    await incoming_mail.run_once(db_session, trigger="manual", actor_id=None)

    later = _mail([("neu.xml", "xml", _fixture_xml())], message_id="<later@example.test>")
    _use(monkeypatch, FakeMailbox({**mails, "999": later}, store_status="OK"))
    report = await incoming_mail.run_once(db_session, trigger="schedule", actor_id=None)

    assert report["status"] == "ok", report
    # The ceiling counts messages that still need work: the new one is filed
    # even though a whole batch of handled mails is still unseen. Its invoice is
    # the fixture the batch already carried, so the digest answers instead of a
    # second document.
    assert report["messages_filed"] == 1
    assert report["documents_imported"] + report["documents_existing"] == 1
    stored = (await db_session.execute(select(IncomingMailMessage.message_key))).scalars().all()
    assert "<later@example.test>" in stored


async def test_a_message_without_a_message_id_keeps_the_folder_namespace(db_session, monkeypatch, tmp_path):
    """UIDs repeat once UIDVALIDITY changes, so it belongs in the identity."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    await _configure(db_session)
    message = EmailMessage()
    message["From"] = "Muster & Soehne GmbH <rechnung@example.test>"
    message["Subject"] = "Rechnung ohne Kennung"
    message["Date"] = "Mon, 05 Jan 2026 10:00:00 +0100"
    message.set_content("Der Beleg liegt im Anhang.")
    message.add_attachment(_fixture_xml(), maintype="application", subtype="xml", filename="rechnung.xml")
    _use(monkeypatch, FakeMailbox({"61": message.as_bytes()}))

    report = await incoming_mail.run_once(db_session, trigger="manual", actor_id=None)

    assert report["status"] == "ok", report
    key = await db_session.scalar(select(IncomingMailMessage.message_key))
    assert key == "uid:7:61"


async def test_an_oversized_message_is_refused_without_being_downloaded(db_session, monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    await _configure(db_session)
    mailbox = _use(
        monkeypatch,
        FakeMailbox(
            {"71": _mail([("riesig.xml", "xml", _fixture_xml())], message_id="<big@example.test>")},
            sizes={"71": incoming_mail.MAX_MESSAGE_BYTES + 1},
        ),
    )

    report = await incoming_mail.run_once(db_session, trigger="manual", actor_id=None)

    assert report["attachments_refused"] == 1
    assert report["documents_imported"] == 0
    # The size was enough to refuse it, so the body never travelled.
    assert mailbox.bodies == []
    record = await db_session.scalar(select(IncomingMailMessage))
    assert record.attachments[0]["code"] == "INCOMING_MAIL_MESSAGE_TOO_LARGE"


async def test_a_folder_with_spaces_is_quoted(db_session, monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    await _configure(db_session, folder="Incoming Invoices")
    mailbox = _use(
        monkeypatch,
        FakeMailbox({"81": _mail([("rechnung.xml", "xml", _fixture_xml())], message_id="<space@example.test>")}),
    )

    await incoming_mail.run_once(db_session, trigger="manual", actor_id=None)

    # Reading and flagging open their own connection, so the folder is selected
    # more than once; every selection must carry the quoting.
    assert set(mailbox.folders) == {'"Incoming Invoices"'}


def test_implicit_tls_verifies_the_mailbox_certificate(monkeypatch):
    """imaplib defaults to an unverified context; the credentials need better."""
    captured: dict[str, object] = {}

    class StubClient:
        def login(self, username, password):
            return "OK", [b""]

    def fake_ssl(host, port, **kwargs):
        captured.update(kwargs)
        return StubClient()

    monkeypatch.setattr(incoming_mail.imaplib, "IMAP4_SSL", fake_ssl)
    settings = incoming_mail.MailboxSettings(
        enabled=True,
        host="imap.example.test",
        port=993,
        security="ssl",
        username="belege@example.test",
        password="geheim",
        folder="INBOX",
        interval_minutes=15,
    )

    incoming_mail.open_mailbox(settings)

    context = captured["ssl_context"]
    assert isinstance(context, ssl.SSLContext)
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True

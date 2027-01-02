"""Read-only projections for the customer portal, plus the two portal mails (#641).

Every function takes the resolved :class:`PortalAccount` and derives the
customer id from it. No function accepts a ``customer_id`` parameter, so there
is nothing for a request to tamper with — that is the IDOR defence, in the
signature instead of in a check someone has to remember.
"""

from __future__ import annotations

import html
import json
import logging
from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256

from fastapi import HTTPException, Request, status
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import settings
from backend.app.core.paths import resolve_data_dir, safe_join
from backend.app.models.commerce import CustomerOrder
from backend.app.models.commercial_document import CommercialDocument, DocumentArtifact, DocumentPayment
from backend.app.models.customer import (
    Customer,
    CustomerAddress,
    CustomerContact,
    CustomerTask,
    CustomerTaxIdentifier,
    PortalAccount,
)
from backend.app.schemas.portal import (
    PortalAddressRead,
    PortalDocumentRead,
    PortalMeRead,
    PortalOrderRead,
    PortalPaymentRead,
)
from backend.app.services.email_service import get_smtp_settings, send_email

logger = logging.getLogger(__name__)

# Only finalised documents are shown. Drafts and validation_failed rows are
# still editable and partly unchecked, so they stay internal; cancelled,
# corrected and replaced rows stay visible, otherwise the history gets a hole.
VISIBLE_STATUSES = ("issued", "cancelled", "corrected", "replaced")
DOCUMENT_LIMIT = 200
ORDER_LIMIT = 100
PAYMENT_LIMIT = 200

MAX_PDF_BYTES = 10 * 1024 * 1024

CHANGE_KIND_LABELS = {
    "billing": "Rechnungsanschrift",
    "delivery": "Lieferanschrift",
    "email": "E-Mail-Adresse",
}


def _settled_subquery():
    """Settled amount per document: payments plus any granted early-payment discount."""
    return (
        select(
            DocumentPayment.document_id.label("document_id"),
            func.coalesce(
                func.sum(DocumentPayment.amount + DocumentPayment.discount_amount),
                0,
            ).label("settled"),
        )
        .group_by(DocumentPayment.document_id)
        .subquery()
    )


def _visible_document_filter(customer_id: int):
    return (
        CommercialDocument.customer_id == customer_id,
        CommercialDocument.technical_status.in_(VISIBLE_STATUSES),
        CommercialDocument.number.is_not(None),
    )


async def list_documents(
    db: AsyncSession,
    account: PortalAccount,
    *,
    kind: str | None = None,
) -> tuple[list[PortalDocumentRead], bool]:
    settled = _settled_subquery()
    document_filter = list(_visible_document_filter(account.customer_id))
    if kind:
        document_filter.append(CommercialDocument.document_type == kind)

    pdf_artifact = (
        select(func.max(DocumentArtifact.id))
        .where(
            DocumentArtifact.document_id == CommercialDocument.id,
            DocumentArtifact.content_type == "application/pdf",
            DocumentArtifact.validation_status == "valid",
        )
        .correlate(CommercialDocument)
        .scalar_subquery()
    )
    statement = (
        select(
            CommercialDocument.id,
            CommercialDocument.number,
            CommercialDocument.document_type,
            CommercialDocument.issue_date,
            CommercialDocument.due_date,
            CommercialDocument.total_amount,
            CommercialDocument.currency,
            CommercialDocument.payment_status,
            CommercialDocument.source_order_id,
            CustomerOrder.number.label("order_number"),
            func.coalesce(settled.c.settled, 0).label("settled"),
            pdf_artifact.label("artifact_id"),
        )
        .outerjoin(settled, settled.c.document_id == CommercialDocument.id)
        .outerjoin(CustomerOrder, CustomerOrder.id == CommercialDocument.source_order_id)
        .where(*document_filter)
        .order_by(CommercialDocument.id.desc())
        .limit(DOCUMENT_LIMIT + 1)
    )
    rows = (await db.execute(statement)).all()
    truncated = len(rows) > DOCUMENT_LIMIT

    items = []
    for row in rows[:DOCUMENT_LIMIT]:
        total = Decimal(row.total_amount or 0)
        paid = Decimal(row.settled or 0)
        items.append(
            PortalDocumentRead(
                id=row.id,
                number=row.number,
                document_type=row.document_type,
                issue_date=row.issue_date,
                due_date=row.due_date,
                total_amount=total,
                paid_amount=paid,
                open_amount=max(Decimal("0.00"), total - paid),
                currency=row.currency,
                payment_status=row.payment_status,
                order_id=row.source_order_id,
                order_number=row.order_number,
                artifact_id=row.artifact_id,
            )
        )
    return items, truncated


async def own_document(db: AsyncSession, account: PortalAccount, document_id: int) -> CommercialDocument:
    """Resolve a document that belongs to this customer, or answer 404.

    A foreign document must look non-existent, not forbidden: a 403 would
    confirm that the number exists.
    """
    document = await db.scalar(
        select(CommercialDocument).where(
            CommercialDocument.id == document_id,
            *_visible_document_filter(account.customer_id),
        )
    )
    if document is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Beleg nicht gefunden")
    return document


async def document_pdf(
    db: AsyncSession,
    account: PortalAccount,
    document_id: int,
) -> tuple[bytes, str]:
    """Return the immutable PDF of one of the customer's own documents."""
    document = await own_document(db, account, document_id)
    artifact = await db.scalar(
        select(DocumentArtifact)
        .where(
            DocumentArtifact.document_id == document.id,
            DocumentArtifact.content_type == "application/pdf",
            DocumentArtifact.validation_status == "valid",
        )
        .order_by(DocumentArtifact.id.desc())
        .limit(1)
    )
    if artifact is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Kein PDF vorhanden")

    try:
        if artifact.storage_path:
            content = safe_join(resolve_data_dir(), artifact.storage_path).read_bytes()
        elif artifact.content is not None:
            content = artifact.content
        else:
            content = b""
    except (OSError, ValueError):
        content = b""
    if not content or len(content) > MAX_PDF_BYTES or sha256(content).hexdigest() != artifact.sha256:
        # Fail closed: a broken artifact is a refused download, never a stale file.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Der Beleg konnte nicht geprüft ausgeliefert werden",
        )
    return content, document.number or f"beleg-{document.id}"


async def list_orders(db: AsyncSession, account: PortalAccount) -> list[PortalOrderRead]:
    """One row per order and currency.

    A quotation, order confirmation or delivery note carries no receivable, so
    it counts as a document but adds nothing to the balance; and documents in
    different currencies are never added together — an order that mixes them
    appears once per currency.
    """
    settled = _settled_subquery()
    open_amount = CommercialDocument.total_amount - func.coalesce(settled.c.settled, 0)
    # Only documents that still owe money add to the balance: quotations, order
    # confirmations and delivery notes carry no receivable at all, and a
    # cancelled or written-off document no longer does.
    owed = case((CommercialDocument.payment_status.in_(("unpaid", "partially_paid")), open_amount), else_=0)
    statement = (
        select(
            CustomerOrder.id,
            CustomerOrder.number,
            CustomerOrder.status,
            CustomerOrder.created_at,
            CommercialDocument.currency,
            func.count(CommercialDocument.id).label("document_count"),
            func.coalesce(func.sum(owed), 0).label("open_amount"),
        )
        .outerjoin(
            CommercialDocument,
            (CommercialDocument.source_order_id == CustomerOrder.id)
            & CommercialDocument.technical_status.in_(VISIBLE_STATUSES),
        )
        .outerjoin(settled, settled.c.document_id == CommercialDocument.id)
        .where(CustomerOrder.customer_id == account.customer_id)
        .group_by(CustomerOrder.id, CommercialDocument.currency)
        .order_by(CustomerOrder.id.desc(), CommercialDocument.currency)
        .limit(ORDER_LIMIT)
    )
    rows = (await db.execute(statement)).all()
    orders: list[PortalOrderRead] = []
    for row in rows:
        created = row.created_at.date() if isinstance(row.created_at, datetime) else row.created_at
        orders.append(
            PortalOrderRead(
                id=row.id,
                number=row.number,
                status=row.status,
                created_on=created,
                document_count=int(row.document_count or 0),
                open_amount=max(Decimal("0.00"), Decimal(row.open_amount or 0)),
                currency=row.currency or "EUR",
            )
        )
    return orders


async def list_payments(db: AsyncSession, account: PortalAccount) -> list[PortalPaymentRead]:
    statement = (
        select(
            DocumentPayment.id,
            DocumentPayment.paid_at,
            DocumentPayment.document_id,
            DocumentPayment.amount,
            DocumentPayment.currency,
            DocumentPayment.method,
            DocumentPayment.reference,
            CommercialDocument.number.label("document_number"),
        )
        .join(CommercialDocument, CommercialDocument.id == DocumentPayment.document_id)
        .where(*_visible_document_filter(account.customer_id))
        .order_by(DocumentPayment.paid_at.desc(), DocumentPayment.id.desc())
        .limit(PAYMENT_LIMIT)
    )
    rows = (await db.execute(statement)).all()
    return [
        PortalPaymentRead(
            id=row.id,
            paid_at=row.paid_at,
            document_id=row.document_id,
            document_number=row.document_number,
            amount=Decimal(row.amount or 0),
            currency=row.currency,
            method=row.method,
            reference=row.reference,
        )
        for row in rows
    ]


async def account_me(db: AsyncSession, account: PortalAccount) -> PortalMeRead:
    customer = await db.get(Customer, account.customer_id)
    if customer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Kunde nicht gefunden")

    addresses = (
        await db.scalars(
            select(CustomerAddress)
            .where(CustomerAddress.customer_id == customer.id)
            .order_by(CustomerAddress.is_default.desc(), CustomerAddress.id)
        )
    ).all()
    billing = next((row for row in addresses if row.kind == "billing"), None)
    delivery = next((row for row in addresses if row.kind == "delivery"), None)

    contact = await db.scalar(
        select(CustomerContact)
        .where(CustomerContact.customer_id == customer.id)
        .order_by(CustomerContact.is_primary.desc(), CustomerContact.id)
        .limit(1)
    )
    identifiers = (
        await db.scalars(
            select(CustomerTaxIdentifier)
            .where(CustomerTaxIdentifier.customer_id == customer.id)
            .order_by(CustomerTaxIdentifier.id)
        )
    ).all()
    # The VAT id is not editable in the portal, but the customer must be able to
    # see which one we invoice with, so it is read out here.
    vat = next((row.value for row in identifiers if "vat" in row.kind.lower()), None)

    return PortalMeRead(
        display_name=customer.display_name,
        company_name=customer.company_name,
        first_name=customer.first_name,
        last_name=customer.last_name,
        vat_id=vat,
        email=account.email,
        phone=contact.phone if contact is not None else None,
        locale=customer.preferred_locale or "de",
        billing=_address_read(billing),
        delivery=_address_read(delivery),
    )


async def account_locale(db: AsyncSession, account: PortalAccount) -> str:
    """The language the customer reads, so the mail matches the portal."""
    customer = await db.get(Customer, account.customer_id)
    return (customer.preferred_locale if customer is not None else None) or "de"


def _address_read(row: CustomerAddress | None) -> PortalAddressRead | None:
    if row is None:
        return None
    return PortalAddressRead(
        kind=row.kind,
        label=row.label,
        street=row.street,
        postal_code=row.postal_code,
        city=row.city,
        country_code=row.country_code,
    )


async def record_change_request(db: AsyncSession, account: PortalAccount, payload) -> CustomerTask:
    """Park a customer's change wish as a dated task in the customer file.

    The customer may not write ``customers`` or ``customer_addresses`` directly:
    an invoice address typed by the customer and never seen by staff is how
    wrong invoices happen. A task in the customer file is where staff already
    look, so no second inbox is created.
    """
    label = CHANGE_KIND_LABELS.get(payload.kind, payload.kind)
    details = {
        "source": "portal",
        "portal_account_id": account.id,
        "kind": payload.kind,
        "street": payload.street,
        "postal_code": payload.postal_code,
        "city": payload.city,
        "country_code": payload.country_code,
        "email": payload.email,
        "note": payload.note,
    }
    task = CustomerTask(
        customer_id=account.customer_id,
        kind="task",
        title=f"Kundenportal: Änderungswunsch {label}"[:255],
        details=json.dumps(details, ensure_ascii=False),
        due_date=date.today(),
    )
    db.add(task)
    await db.commit()
    return task


async def save_phone(db: AsyncSession, account: PortalAccount, phone: str | None) -> None:
    """Store the phone number on the primary contact, without staff review.

    Everything else that lands on a document waits for a human; a phone number
    does not, so the portal writes it straight through.
    """
    contact = await db.scalar(
        select(CustomerContact)
        .where(CustomerContact.customer_id == account.customer_id)
        .order_by(CustomerContact.is_primary.desc(), CustomerContact.id)
        .limit(1)
    )
    if contact is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Kein Kontakt hinterlegt")
    contact.phone = phone or None
    await db.commit()


def portal_link(base_url: str, raw_token: str, path: str, mode: str) -> str:
    """Build the mailed link; ``mode`` tells the page which token it is holding."""
    return f"{base_url.rstrip('/')}{path}?mode={mode}&token={raw_token}"


def public_base_url(request: Request) -> str:
    """Absolute base for mailed links; a declared public origin wins over the header."""
    if settings.printops_public_origin:
        return settings.printops_public_origin.rstrip("/")
    return str(request.base_url).rstrip("/")


_MAIL_TEXT = {
    "de": {
        "invite_subject": "Ihr Zugang zum Kundenportal",
        "invite_body": (
            "für Sie wurde ein Zugang zum Kundenportal eingerichtet. "
            "Über den folgenden Link setzen Sie Ihr Passwort. Der Link ist 14 Tage gültig "
            "und kann einmal verwendet werden."
        ),
        "invite_button": "Passwort setzen",
        "reset_subject": "Passwort zurücksetzen",
        "reset_body": (
            "Sie haben ein neues Passwort für das Kundenportal angefordert. "
            "Der Link ist 60 Minuten gültig und kann einmal verwendet werden."
        ),
        "reset_button": "Neues Passwort setzen",
    },
    "en": {
        "invite_subject": "Your access to the customer portal",
        "invite_body": (
            "an account has been created for you in the customer portal. "
            "Use the link below to set your password. It is valid for 14 days "
            "and can be used once."
        ),
        "invite_button": "Set password",
        "reset_subject": "Reset your password",
        "reset_body": (
            "you asked for a new password for the customer portal. "
            "The link is valid for 60 minutes and can be used once."
        ),
        "reset_button": "Set a new password",
    },
}


def _mail_html(title: str, body: str, url: str, button: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="de"><head><meta charset="utf-8"></head>
<body style="font-family:Arial,sans-serif;line-height:1.6;color:#1a1a1a;max-width:560px;margin:0 auto;padding:20px">
<div style="background:#00ae42;padding:20px;border-radius:8px 8px 0 0">
<h1 style="color:#fff;margin:0;font-size:20px">{html.escape(title)}</h1></div>
<div style="background:#f5f5f5;padding:24px;border:1px solid #e5e5e5;border-top:0;border-radius:0 0 8px 8px">
<p style="font-size:15px;margin:0 0 16px">{html.escape(body)}</p>
<p style="margin:24px 0"><a href="{html.escape(url)}"
style="display:inline-block;background:#00ae42;color:#fff;padding:12px 28px;text-decoration:none;border-radius:6px;font-weight:600">{html.escape(button)}</a></p>
<p style="font-size:13px;color:#6b6b6b;margin:16px 0 0">{html.escape(url)}</p>
</div></body></html>"""


async def send_portal_mail(db: AsyncSession, account: PortalAccount, *, purpose: str, link: str, locale: str) -> bool:
    """Mail an invite or reset link. Returns False when SMTP is not configured."""
    smtp = await get_smtp_settings(db)
    if smtp is None:
        return False
    texts = _MAIL_TEXT["en" if (locale or "de").lower().startswith("en") else "de"]
    if purpose == "invite":
        subject = texts["invite_subject"]
        body = texts["invite_body"]
        button = texts["invite_button"]
    else:
        subject = texts["reset_subject"]
        body = texts["reset_body"]
        button = texts["reset_button"]

    try:
        send_email(smtp, account.email, subject, f"{body}\n\n{link}\n", _mail_html(subject, body, link, button))
    except Exception:  # noqa: BLE001 - a failed mail must not fail the request
        logger.warning("Portal-Mail an Konto %s konnte nicht gesendet werden", account.id, exc_info=True)
        return False
    return True

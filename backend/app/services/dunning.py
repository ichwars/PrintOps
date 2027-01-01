"""Dunning: which stage is next, when it is due, and raising it exactly once.

A stage is a configured step (deadline, fee, interest, new deadline). Raising a
stage creates the reminder document that carries it and records the step, so a
stage is never raised twice: the pair of document and level is unique.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from backend.app.models.commercial_document import (
    CommercialDocument,
    CommercialDocumentLine,
    DocumentDunningNotice,
)
from backend.app.models.document_configuration import DocumentConfiguration, DunningPolicy
from backend.app.schemas.commercial_document import (
    DocumentDunningNoticeRead,
    DunningStageRead,
    DunningStatusRead,
    PrepareDunningNoticeCommand,
)
from backend.app.services.commercial_documents import create_successor
from backend.app.services.document_catalog import DOCUMENT_CAPABILITIES, DocumentType
from backend.app.services.order_errors import ResourceNotFoundError

PAYMENT_REMINDER = "payment_reminder"
DUNNING_NOTICE = "dunning_notice"

_DUNNABLE_TYPES = frozenset(
    document_type
    for document_type, capability in DOCUMENT_CAPABILITIES.items()
    if DocumentType.PAYMENT_REMINDER in capability.allowed_successors
)
"""Types the catalogue allows a reminder for — the ones a stage can follow."""

_ZERO = Decimal("0.00")
_DAYS_PER_YEAR = Decimal("365")


class DunningError(ValueError):
    """The requested stage cannot be raised; the message names the reason."""


def kind_for_level(level: int) -> str:
    """The first stage is a reminder, every later stage is a dunning notice."""
    return PAYMENT_REMINDER if level <= 1 else DUNNING_NOTICE


def _money(value) -> Decimal:
    try:
        return Decimal(str(value)).quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError, ValueError):
        return _ZERO


def _rate(value) -> Decimal:
    """The configured rate as stored, without rounding it into a percentage."""
    try:
        rate = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return _ZERO
    return rate if rate.is_finite() and rate > 0 else _ZERO


async def _load(session: AsyncSession, document_id: int, *, lock: bool = False) -> CommercialDocument:
    statement = (
        select(CommercialDocument)
        .where(CommercialDocument.id == document_id)
        .options(
            selectinload(CommercialDocument.snapshot),
            selectinload(CommercialDocument.payments),
        )
    )
    if lock:
        statement = statement.with_for_update()
    document = await session.scalar(statement)
    if document is None:
        raise ResourceNotFoundError(f"Commercial document {document_id} was not found")
    return document


async def _dunning_policy(session: AsyncSession, document: CommercialDocument) -> DunningPolicy | None:
    """Return the dunning policy of the configuration this document belongs to."""
    configuration: DocumentConfiguration | None = None
    snapshot = document.snapshot
    if snapshot is not None and snapshot.configuration_id is not None:
        configuration = await session.get(DocumentConfiguration, snapshot.configuration_id)
    if configuration is None:
        configuration = await session.scalar(
            select(DocumentConfiguration)
            .where(
                DocumentConfiguration.business_profile_id == document.business_profile_id,
                DocumentConfiguration.document_type == document.document_type,
                DocumentConfiguration.language == document.language,
                DocumentConfiguration.status == "active",
            )
            .order_by(DocumentConfiguration.effective_from.desc(), DocumentConfiguration.version.desc())
        )
    if configuration is None:
        return None
    return await session.scalar(
        select(DunningPolicy)
        .where(DunningPolicy.configuration_id == configuration.id)
        .options(selectinload(DunningPolicy.stages))
    )


async def _notices(session: AsyncSession, document_id: int) -> list[DocumentDunningNotice]:
    rows = await session.scalars(
        select(DocumentDunningNotice)
        .where(DocumentDunningNotice.document_id == document_id)
        .order_by(DocumentDunningNotice.level)
    )
    return list(rows.all())


def _stages(policy: DunningPolicy | None) -> list[DunningStageRead]:
    if policy is None or not policy.enabled:
        return []
    return [DunningStageRead.model_validate(stage) for stage in policy.stages]


def _charge_base(document: CommercialDocument, notices: list[DocumentDunningNotice]) -> date | None:
    """Interest runs from the last stage raised, otherwise from the due date."""
    if notices:
        return notices[-1].raised_on
    return document.due_date


def _interest(
    document: CommercialDocument,
    stage: DunningStageRead,
    policy: DunningPolicy,
    days: int,
) -> Decimal:
    if not stage.charge_interest or days <= 0:
        return _ZERO
    rate = _rate(policy.annual_interest_rate)
    if rate <= 0:
        return _ZERO
    open_amount = document.open_amount if document.open_amount is not None else document.total_amount
    return (open_amount * rate / Decimal("100") * Decimal(days) / _DAYS_PER_YEAR).quantize(Decimal("0.01"))


def _status(
    document: CommercialDocument,
    policy: DunningPolicy | None,
    notices: list[DocumentDunningNotice],
    today: date,
) -> DunningStatusRead:
    stages = _stages(policy)
    current_level = notices[-1].level if notices else 0
    next_stage = next((stage for stage in stages if stage.level > current_level), None)
    base = _charge_base(document, notices)
    overdue_days = max((today - document.due_date).days, 0) if document.due_date is not None else 0
    since_base = max((today - base).days, 0) if base is not None else 0
    open_amount = document.open_amount if document.open_amount is not None else document.total_amount

    blocked: str | None = None
    if not stages:
        blocked = "no_dunning_stages"
    elif open_amount <= 0:
        blocked = "nothing_open"
    elif document.technical_status != "issued" or DocumentType(document.document_type) not in _DUNNABLE_TYPES:
        blocked = "document_not_dunnable"
    elif next_stage is None:
        blocked = "final_stage_reached"
    elif base is None:
        blocked = "no_due_date"
    elif today < base:
        # A stage with no wait at all still waits for the payment due date.
        blocked = "deadline_not_reached"
    elif since_base < next_stage.wait_days:
        blocked = "deadline_not_reached"

    return DunningStatusRead(
        document_id=document.id,
        payment_status=document.payment_status,
        open_amount=open_amount,
        due_date=document.due_date,
        overdue_days=overdue_days,
        current_level=current_level,
        next_level=next_stage.level if next_stage is not None else None,
        next_kind=kind_for_level(next_stage.level) if next_stage is not None else None,
        next_stage=next_stage,
        due_now=blocked is None,
        blocked_reason=blocked,
        stages=stages,
    )


async def dunning_status(
    session: AsyncSession,
    document_id: int,
    *,
    run_on: date | None = None,
) -> DunningStatusRead:
    """Return the dunning ladder of a document with the stage that is next."""
    document = await _load(session, document_id)
    policy = await _dunning_policy(session, document)
    notices = await _notices(session, document.id)
    return _status(document, policy, notices, run_on or date.today())


async def prepare_dunning_notice(
    session: AsyncSession,
    document_id: int,
    command: PrepareDunningNoticeCommand,
    *,
    actor_id: int | None,
) -> tuple[DocumentDunningNoticeRead, int | None, bool]:
    """Raise the next dunning stage once, creating the reminder that carries it.

    The flag tells whether a stage was raised now. A stage that is already
    recorded, or a run that loses the race for it, answers with the recorded
    step and the reminder it produced instead of a second one.
    """
    document = await _load(session, document_id, lock=True)
    policy = await _dunning_policy(session, document)
    notices = await _notices(session, document.id)
    today = command.run_on or date.today()
    status = _status(document, policy, notices, today)

    if status.next_stage is None:
        if status.blocked_reason == "final_stage_reached" and notices:
            return DocumentDunningNoticeRead.model_validate(notices[-1]), notices[-1].notice_document_id, False
        raise DunningError(f"The next dunning stage cannot be raised ({status.blocked_reason})")
    if not status.due_now:
        raise DunningError(f"The next dunning stage is not due yet ({status.blocked_reason})")
    if policy is None:  # a stage only exists through an enabled policy
        raise DunningError("The dunning policy is missing")

    stage = status.next_stage
    kind = kind_for_level(stage.level)
    base = _charge_base(document, notices)
    days = max((today - base).days, 0) if base is not None else 0
    interest = _interest(document, stage, policy, days)
    new_due_date = today + timedelta(days=stage.new_due_days)
    open_amount = document.open_amount if document.open_amount is not None else document.total_amount
    successor = await create_successor(session, document.id, kind, actor_id=actor_id)
    successor.dunning_level = stage.level
    # A reminder repeats the open balance and adds no VAT of its own, so it
    # replaces the copied invoice lines with a single tax-free position and
    # names the invoice whose balance it claims. Without both, the ordinary
    # issuance validation would refuse the draft it just created.
    successor.lines = [
        CommercialDocumentLine(
            position=1,
            description=f"Offener Betrag aus Rechnung {document.number or document.id}",
            quantity=Decimal("1.000"),
            unit_code="C62",
            unit_price=open_amount,
            net_amount=open_amount,
            tax_category_code="O",
            tax_rate=Decimal("0.00"),
            line_kind="text",
        )
    ]
    successor.subtotal_amount = open_amount
    successor.tax_amount = _ZERO
    successor.total_amount = open_amount
    successor.open_amount = open_amount
    successor.due_date = new_due_date
    payload = dict(successor.content_options or {})
    payload["invoice_document_id"] = document.id
    payload["dunning"] = {
        "level": stage.level,
        "fee": str(_money(stage.fee)),
        "interest": str(interest),
        "new_due_date": new_due_date.isoformat(),
        "reason": command.reason,
    }
    successor.content_options = payload
    notice = DocumentDunningNotice(
        document_id=document.id,
        notice_document_id=successor.id,
        level=stage.level,
        kind=kind,
        wait_days=stage.wait_days,
        fee=_money(stage.fee),
        interest=interest,
        new_due_date=new_due_date,
        raised_on=today,
        created_by_id=actor_id,
    )
    session.add(notice)
    try:
        await session.flush()
    except IntegrityError:
        # Two runs of the same stage in parallel: the winner's step stands.
        await session.rollback()
        winner = await session.scalar(
            select(DocumentDunningNotice).where(
                DocumentDunningNotice.document_id == document.id,
                DocumentDunningNotice.level == stage.level,
            )
        )
        if winner is None:
            raise DunningError("The dunning stage could not be recorded") from None
        return DocumentDunningNoticeRead.model_validate(winner), winner.notice_document_id, False
    await session.refresh(notice)
    return DocumentDunningNoticeRead.model_validate(notice), successor.id, True


__all__ = [
    "DUNNING_NOTICE",
    "PAYMENT_REMINDER",
    "DunningError",
    "dunning_status",
    "kind_for_level",
    "prepare_dunning_notice",
]

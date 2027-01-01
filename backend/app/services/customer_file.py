"""Customer file: merged history and dated tasks/follow-ups (#641).

The history merges three sources that already exist — commercial documents,
orders and print batches — into one timeline. Each source is capped so a
customer with thousands of documents cannot stall the request; the response
says whether a cap was hit instead of quietly returning a partial list.

Tasks and follow-ups date a row inside the customer file. They sit next to the
single ``Customer.notes`` text field rather than replacing it, so the existing
notes stay the free-form record and this table carries what has a due date.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import cast

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.commerce import CustomerOrder
from backend.app.models.commercial_document import CommercialDocument
from backend.app.models.customer import Customer, CustomerTask
from backend.app.models.print_batch import PrintBatch
from backend.app.schemas.customer_file import (
    CustomerHistoryEntry,
    CustomerHistoryKind,
    CustomerHistoryResponse,
    CustomerTaskCreate,
    CustomerTaskKind,
    CustomerTaskListItem,
    CustomerTaskListResponse,
    CustomerTaskSortKey,
    CustomerTaskStatus,
    CustomerTaskUpdate,
)
from backend.app.services.order_errors import ResourceNotFoundError, VersionConflictError

# Per-source ceiling for the merged timeline. A customer file is a working
# surface, not an export; the UI reports the truncation flag instead of paging
# a source that may never end.
SOURCE_CAP = 1000

_TASK_SCALAR_FIELDS = ("kind", "title", "details", "due_date", "assigned_user_id", "status")
_HISTORY_KINDS: tuple[CustomerHistoryKind, ...] = ("document", "order", "print_run")


def parse_history_kinds(raw: str | None) -> list[CustomerHistoryKind] | None:
    """Split the comma separated ``kinds`` filter and reject unknown values.

    The timeline is a read surface, so an unknown source name is a client error
    rather than something to ignore: a typo would silently widen the list.
    """

    if raw is None:
        return None
    wanted = [part.strip() for part in raw.split(",") if part.strip() != ""]
    if not wanted:
        return None
    unknown = [kind for kind in wanted if kind not in _HISTORY_KINDS]
    if unknown:
        raise ValueError(f"Unknown history kind: {unknown[0]}")
    return [cast(CustomerHistoryKind, kind) for kind in wanted]


def _like(term: str) -> str:
    return f"%{term.lower()}%"


def _as_date(value: datetime | date | None) -> date:
    if value is None:
        return date.today()
    if isinstance(value, datetime):
        return value.date()
    return value


@dataclass(frozen=True)
class _SourceSlice:
    entries: list[CustomerHistoryEntry]
    truncated: bool


async def _document_slice(session: AsyncSession, customer_id: int, search: str | None) -> _SourceSlice:
    statement = select(
        CommercialDocument.id,
        CommercialDocument.document_type,
        CommercialDocument.number,
        CommercialDocument.external_issuer_number,
        CommercialDocument.business_status,
        CommercialDocument.issue_date,
        CommercialDocument.created_at,
        CommercialDocument.total_amount,
        CommercialDocument.currency,
    ).where(CommercialDocument.customer_id == customer_id)
    if search:
        pattern = _like(search)
        statement = statement.where(
            or_(
                func.lower(func.coalesce(CommercialDocument.number, "")).like(pattern),
                func.lower(func.coalesce(CommercialDocument.external_issuer_number, "")).like(pattern),
                func.lower(CommercialDocument.document_type).like(pattern),
                func.lower(CommercialDocument.business_status).like(pattern),
            )
        )
    # The cap has to keep the newest entries of the timeline, and the timeline
    # is dated by the issue date, so the capped query orders by that same
    # effective date; ordering by creation time would drop a recently issued
    # older document while keeping a freshly imported backdated one.
    effective_date = func.coalesce(CommercialDocument.issue_date, func.date(CommercialDocument.created_at))
    statement = statement.order_by(effective_date.desc(), CommercialDocument.id.desc())
    rows = (await session.execute(statement.limit(SOURCE_CAP + 1))).all()
    truncated = len(rows) > SOURCE_CAP
    entries = [
        CustomerHistoryEntry(
            kind="document",
            id=row.id,
            reference=row.number or row.external_issuer_number,
            label=row.document_type,
            status=row.business_status,
            occurred_on=_as_date(row.issue_date or row.created_at),
            amount=row.total_amount,
            currency=row.currency,
            target_path=f"/orders/lexware?document={row.id}",
        )
        for row in rows[:SOURCE_CAP]
    ]
    return _SourceSlice(entries=entries, truncated=truncated)


async def _order_slice(session: AsyncSession, customer_id: int, search: str | None) -> _SourceSlice:
    statement = select(
        CustomerOrder.id,
        CustomerOrder.number,
        CustomerOrder.status,
        CustomerOrder.created_at,
        CustomerOrder.accepted_snapshot,
    ).where(CustomerOrder.customer_id == customer_id)
    if search:
        pattern = _like(search)
        statement = statement.where(
            or_(
                func.lower(CustomerOrder.number).like(pattern),
                func.lower(CustomerOrder.status).like(pattern),
            )
        )
    statement = statement.order_by(CustomerOrder.id.desc())
    rows = (await session.execute(statement.limit(SOURCE_CAP + 1))).all()
    truncated = len(rows) > SOURCE_CAP
    entries = [
        CustomerHistoryEntry(
            kind="order",
            id=row.id,
            reference=row.number,
            label=_order_label(row.accepted_snapshot),
            status=row.status,
            occurred_on=_as_date(row.created_at),
            target_path=f"/orders/{row.id}",
        )
        for row in rows[:SOURCE_CAP]
    ]
    return _SourceSlice(entries=entries, truncated=truncated)


def _order_label(snapshot: object) -> str:
    """Name the order by its accepted content, not by its number.

    ``accepted_snapshot`` is the calculation snapshot an offer carried, so the
    title sits under ``calculation``; the flat shapes below cover older and
    hand-built snapshots rather than being the normal case.
    """
    if not isinstance(snapshot, dict):
        return ""
    calculation = snapshot.get("calculation")
    if isinstance(calculation, dict):
        value = calculation.get("title")
        if isinstance(value, str) and value.strip():
            return value.strip()
    for key in ("title", "summary"):
        value = snapshot.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    positions = snapshot.get("positions") or snapshot.get("lines")
    if isinstance(positions, list):
        for position in positions:
            if not isinstance(position, dict):
                continue
            description = position.get("description") or position.get("name")
            if isinstance(description, str) and description.strip():
                return description.strip()
    return ""


async def _print_run_slice(session: AsyncSession, customer_id: int, search: str | None) -> _SourceSlice:
    statement = (
        select(
            PrintBatch.id,
            PrintBatch.name,
            PrintBatch.status,
            PrintBatch.quantity,
            PrintBatch.created_at,
            PrintBatch.completed_at,
        )
        .join(CustomerOrder, CustomerOrder.id == PrintBatch.order_id)
        .where(CustomerOrder.customer_id == customer_id)
    )
    if search:
        pattern = _like(search)
        statement = statement.where(
            or_(
                func.lower(PrintBatch.name).like(pattern),
                func.lower(PrintBatch.status).like(pattern),
            )
        )
    statement = statement.order_by(PrintBatch.id.desc())
    rows = (await session.execute(statement.limit(SOURCE_CAP + 1))).all()
    truncated = len(rows) > SOURCE_CAP
    entries = [
        CustomerHistoryEntry(
            kind="print_run",
            id=row.id,
            reference=row.name,
            label=f"{row.quantity}x" if row.quantity and row.quantity > 1 else "",
            status=row.status,
            occurred_on=_as_date(row.completed_at or row.created_at),
            target_path=f"/queue?batch={row.id}",
        )
        for row in rows[:SOURCE_CAP]
    ]
    return _SourceSlice(entries=entries, truncated=truncated)


async def list_customer_history(
    session: AsyncSession,
    customer_id: int,
    *,
    search: str | None = None,
    kinds: list[CustomerHistoryKind] | None = None,
    limit: int = 50,
    offset: int = 0,
) -> CustomerHistoryResponse:
    await _require_customer(session, customer_id)
    wanted = tuple(kinds) if kinds else _HISTORY_KINDS
    unknown = [kind for kind in wanted if kind not in _HISTORY_KINDS]
    if unknown:
        raise ValueError(f"Unknown history kind: {unknown[0]}")

    slices: list[_SourceSlice] = []
    if "document" in wanted:
        slices.append(await _document_slice(session, customer_id, search))
    if "order" in wanted:
        slices.append(await _order_slice(session, customer_id, search))
    if "print_run" in wanted:
        slices.append(await _print_run_slice(session, customer_id, search))

    merged = [entry for source in slices for entry in source.entries]
    merged.sort(key=lambda entry: (entry.occurred_on, entry.id), reverse=True)
    window = merged[offset : offset + limit]
    return CustomerHistoryResponse(
        items=window,
        total=len(merged),
        limit=limit,
        offset=offset,
        truncated=any(source.truncated for source in slices),
    )


async def _require_customer(session: AsyncSession, customer_id: int) -> Customer:
    customer = await session.get(Customer, customer_id)
    if customer is None:
        raise ResourceNotFoundError(f"Customer {customer_id} was not found")
    return customer


def _task_filters(
    statement,
    *,
    customer_id: int | None,
    status: CustomerTaskStatus | None,
    kind: CustomerTaskKind | None,
    search: str | None,
):
    if customer_id is not None:
        statement = statement.where(CustomerTask.customer_id == customer_id)
    if status is not None:
        statement = statement.where(CustomerTask.status == status)
    if kind is not None:
        statement = statement.where(CustomerTask.kind == kind)
    if search:
        pattern = _like(search)
        statement = statement.where(
            or_(
                func.lower(CustomerTask.title).like(pattern),
                func.lower(func.coalesce(CustomerTask.details, "")).like(pattern),
            )
        )
    return statement


def _task_order(sort: CustomerTaskSortKey, descending: bool):
    column = {
        "due_date": CustomerTask.due_date,
        "title": CustomerTask.title,
        "status": CustomerTask.status,
        "created_at": CustomerTask.created_at,
    }[sort]
    primary = column.desc() if descending else column.asc()
    # Rows without a due date sort last for the default order: an undated task
    # is not "due earliest", it simply has no date yet.
    if sort == "due_date":
        nulls_last = CustomerTask.due_date.is_(None).asc()
        return (nulls_last, primary, CustomerTask.id.asc())
    return (primary, CustomerTask.id.asc())


async def list_customer_tasks(
    session: AsyncSession,
    *,
    customer_id: int | None,
    status: CustomerTaskStatus | None = None,
    kind: CustomerTaskKind | None = None,
    search: str | None = None,
    due_before: date | None = None,
    sort: CustomerTaskSortKey = "due_date",
    descending: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> CustomerTaskListResponse:
    if customer_id is not None:
        await _require_customer(session, customer_id)

    statement = _task_filters(
        select(CustomerTask, Customer.display_name).join(Customer, Customer.id == CustomerTask.customer_id),
        customer_id=customer_id,
        status=status,
        kind=kind,
        search=search,
    )
    if due_before is not None:
        statement = statement.where(CustomerTask.due_date.is_not(None), CustomerTask.due_date <= due_before)

    count_statement = _task_filters(
        select(func.count()).select_from(CustomerTask),
        customer_id=customer_id,
        status=status,
        kind=kind,
        search=search,
    )
    if due_before is not None:
        count_statement = count_statement.where(
            CustomerTask.due_date.is_not(None),
            CustomerTask.due_date <= due_before,
        )
    total = int(await session.scalar(count_statement) or 0)
    ordered = statement.order_by(*_task_order(sort, descending)).offset(offset).limit(limit)
    rows = (await session.execute(ordered)).all()
    return CustomerTaskListResponse(
        items=[
            CustomerTaskListItem(
                id=task.id,
                customer_id=task.customer_id,
                kind=cast(CustomerTaskKind, task.kind),
                title=task.title,
                details=task.details,
                due_date=task.due_date,
                status=cast(CustomerTaskStatus, task.status),
                assigned_user_id=task.assigned_user_id,
                completed_at=task.completed_at,
                version=task.version,
                created_at=task.created_at,
                updated_at=task.updated_at,
                customer_display_name=display_name,
            )
            for task, display_name in rows
        ],
        total=total,
        limit=limit,
        offset=offset,
    )


async def create_task(session: AsyncSession, customer_id: int, data: CustomerTaskCreate) -> CustomerTask:
    await _require_customer(session, customer_id)
    task = CustomerTask(
        customer_id=customer_id,
        kind=data.kind,
        title=data.title,
        details=data.details,
        due_date=data.due_date,
        assigned_user_id=data.assigned_user_id,
        status="open",
        version=1,
    )
    session.add(task)
    await session.flush()
    await session.refresh(task)
    return task


async def update_task(
    session: AsyncSession,
    customer_id: int,
    task_id: int,
    data: CustomerTaskUpdate,
) -> CustomerTask:
    await _require_customer(session, customer_id)
    task = await session.get(CustomerTask, task_id)
    if task is None or task.customer_id != customer_id:
        raise ResourceNotFoundError(f"Task {task_id} was not found for customer {customer_id}")

    values = data.model_dump(include=set(_TASK_SCALAR_FIELDS))
    completed_at = task.completed_at
    if data.status == "done" and task.status != "done":
        completed_at = datetime.now(UTC)
    elif data.status != "done":
        completed_at = None
    values["completed_at"] = completed_at

    result = await session.execute(
        update(CustomerTask)
        .where(CustomerTask.id == task_id, CustomerTask.version == data.version)
        .values(**values, version=CustomerTask.version + 1)
        .returning(CustomerTask.version)
        .execution_options(synchronize_session=False)
    )
    if result.one_or_none() is None:
        raise VersionConflictError(f"Task {task_id} changed concurrently; reload it and retry")
    await session.refresh(task)
    return task


async def delete_task(session: AsyncSession, customer_id: int, task_id: int) -> None:
    await _require_customer(session, customer_id)
    task = await session.get(CustomerTask, task_id)
    if task is None or task.customer_id != customer_id:
        raise ResourceNotFoundError(f"Task {task_id} was not found for customer {customer_id}")
    await session.delete(task)

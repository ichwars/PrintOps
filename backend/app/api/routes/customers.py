from __future__ import annotations

from collections import deque
from collections.abc import Awaitable
from datetime import date
from typing import NoReturn, TypeVar
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.auth import RequirePermissionIfAuthEnabled
from backend.app.core.database import DB_SESSION
from backend.app.core.permissions import Permission
from backend.app.core.text_normalization import normalize_case_insensitive_key
from backend.app.models.customer import Customer, CustomerAccount
from backend.app.models.user import User
from backend.app.schemas.customer import (
    CustomerAccountResponse,
    CustomerAddressResponse,
    CustomerContactResponse,
    CustomerCreate,
    CustomerDetailResponse,
    CustomerKind,
    CustomerListItem,
    CustomerListResponse,
    CustomerSortDirection,
    CustomerSortKey,
    CustomerStatus,
    CustomerTaxIdentifierResponse,
    CustomerUpdate,
    TaxDecisionRequest,
    TaxDecisionResponse,
    TaxOverrideRequest,
)
from backend.app.schemas.customer_file import (
    BatchInvoiceCreate,
    BatchInvoiceDraftResponse,
    BatchInvoicePreviewResponse,
    CustomerHistoryResponse,
    CustomerTaskCreate,
    CustomerTaskKind,
    CustomerTaskListResponse,
    CustomerTaskResponse,
    CustomerTaskSortKey,
    CustomerTaskStatus,
    CustomerTaskUpdate,
)
from backend.app.services import (
    batch_invoice as batch_invoice_service,
    customer as customer_service,
    customer_file as customer_file_service,
)
from backend.app.services.document_audit import append_audit
from backend.app.services.order_errors import (
    DuplicateBusinessKeyError,
    OrderDomainError,
    ResourceInUseError,
    ResourceNotFoundError,
    VersionConflictError,
)
from backend.app.services.tax_decision import (
    TAX_RULES_2026_1,
    TaxDecisionInput,
    TaxOverride,
    TaxOverrideActor,
    determine_tax,
    override_tax,
)

router = APIRouter(prefix="/customers", tags=["customers"])

_DUPLICATE_MESSAGE = "A customer account with this profile and number already exists"
_GENERIC_INTEGRITY_MESSAGE = "The customer conflicts with existing data"
_DELETE_REFERENCE_MESSAGE = "The customer is referenced and cannot be deleted"
_PROFILE_UNAVAILABLE_MESSAGE = "The selected business profile is no longer available"
_CUSTOMER_UNIQUE_CONSTRAINTS = {
    "uq_customer_account_profile_number",
    "uq_customer_account_customer_profile",
    "uq_customer_tax_identifier",
    "uq_customer_tag_name",
    "uq_customer_tag_name_key",
}
_T = TypeVar("_T")


def _actor_id(actor: User | None) -> int | None:
    return actor.id if actor is not None else None


def _correlation_id(request: Request) -> str:
    existing = getattr(request.state, "correlation_id", None) or request.headers.get("X-Correlation-ID")
    if existing and 1 <= len(str(existing)) <= 128:
        return str(existing)
    return str(uuid4())


def _raise_http_error(error: OrderDomainError) -> NoReturn:
    if isinstance(error, ResourceNotFoundError):
        status_code = status.HTTP_404_NOT_FOUND
        code = "not_found"
    elif isinstance(error, VersionConflictError):
        status_code = status.HTTP_409_CONFLICT
        code = "version_conflict"
    elif isinstance(error, ResourceInUseError):
        status_code = status.HTTP_409_CONFLICT
        code = "resource_in_use"
    elif isinstance(error, DuplicateBusinessKeyError):
        status_code = status.HTTP_409_CONFLICT
        code = "duplicate_business_key"
    else:
        raise error

    raise HTTPException(
        status_code=status_code,
        detail={"code": code, "message": str(error)},
    )


def _integrity_error_sources(error: IntegrityError) -> tuple[BaseException, ...]:
    pending = deque([error.orig])
    sources: list[BaseException] = []
    seen: set[int] = set()

    while pending and len(sources) < 16:
        source = pending.popleft()
        if source is None or id(source) in seen:
            continue
        seen.add(id(source))
        sources.append(source)
        pending.extend((getattr(source, "__cause__", None), getattr(source, "__context__", None)))

    return tuple(sources)


def _error_metadata(sources: tuple[BaseException, ...], *attribute_names: str) -> set[str]:
    values: set[str] = set()
    for source in sources:
        for metadata_source in (source, getattr(source, "diag", None)):
            if metadata_source is None:
                continue
            for attribute_name in attribute_names:
                value = getattr(metadata_source, attribute_name, None)
                if isinstance(value, str):
                    values.add(value.casefold())
    return values


def _classify_integrity_error(
    error: IntegrityError,
    *,
    operation_kind: str,
) -> OrderDomainError | None:
    sources = _integrity_error_sources(error)
    message = " ".join(str(source) for source in sources).casefold()
    constraint_names = _error_metadata(sources, "constraint_name")
    sql_states = _error_metadata(sources, "sqlstate", "pgcode")

    is_foreign_key_error = (
        "23503" in sql_states
        or any(name.endswith("_fkey") for name in constraint_names)
        or "foreign key constraint failed" in message
        or "violates foreign key constraint" in message
    )
    if is_foreign_key_error:
        if operation_kind == "delete":
            return ResourceInUseError(_DELETE_REFERENCE_MESSAGE)
        return ResourceInUseError(_PROFILE_UNAVAILABLE_MESSAGE)

    if "uq_customer_account_profile_number" in constraint_names or (
        "customer_accounts.business_profile_id" in message and "customer_accounts.number" in message
    ):
        return DuplicateBusinessKeyError(_DUPLICATE_MESSAGE)

    is_unique_error = (
        "23505" in sql_states
        or bool(constraint_names & _CUSTOMER_UNIQUE_CONSTRAINTS)
        or "unique constraint failed" in message
        or "duplicate key value violates unique constraint" in message
    )
    if is_unique_error:
        return DuplicateBusinessKeyError(_GENERIC_INTEGRITY_MESSAGE)
    return None


async def _commit_write(
    session: AsyncSession,
    operation: Awaitable[_T],
    *,
    operation_kind: str = "write",
) -> _T:
    try:
        result = await operation
        await session.commit()
        return result
    except IntegrityError as exc:
        await session.rollback()
        classified = _classify_integrity_error(exc, operation_kind=operation_kind)
        if classified is None:
            raise
        raise classified from exc
    except OrderDomainError:
        await session.rollback()
        raise


def _sorted_tag_names(customer: Customer) -> list[str]:
    return sorted(
        (tag.name for tag in customer.tags),
        key=lambda name: (normalize_case_insensitive_key(name), name),
    )


def _serialize_customer(customer: Customer) -> CustomerDetailResponse:
    return CustomerDetailResponse(
        id=customer.id,
        kind=customer.kind,
        display_name=customer.display_name,
        company_name=customer.company_name,
        first_name=customer.first_name,
        last_name=customer.last_name,
        status=customer.status,
        preferred_locale=customer.preferred_locale,
        notes=customer.notes,
        version=customer.version,
        created_at=customer.created_at,
        updated_at=customer.updated_at,
        accounts=[
            CustomerAccountResponse.model_validate(account)
            for account in sorted(customer.accounts, key=lambda child: child.id)
        ],
        contacts=[
            CustomerContactResponse.model_validate(contact)
            for contact in sorted(customer.contacts, key=lambda child: child.id)
        ],
        addresses=[
            CustomerAddressResponse.model_validate(address)
            for address in sorted(customer.addresses, key=lambda child: child.id)
        ],
        tax_identifiers=[
            CustomerTaxIdentifierResponse.model_validate(tax_identifier)
            for tax_identifier in sorted(customer.tax_identifiers, key=lambda child: child.id)
        ],
        tags=_sorted_tag_names(customer),
    )


def _serialize_list_item(customer: Customer, account: CustomerAccount) -> CustomerListItem:
    primary_contact = next(
        (contact for contact in customer.contacts if contact.is_primary),
        None,
    )
    primary_contact_name = None
    if primary_contact is not None:
        name_parts = [primary_contact.first_name, primary_contact.last_name]
        primary_contact_name = " ".join(part for part in name_parts if part) or None

    billing_address = next(
        (address for address in customer.addresses if address.kind == "billing" and address.is_default),
        None,
    )
    return CustomerListItem(
        id=customer.id,
        business_profile_id=account.business_profile_id,
        account_number=account.number,
        preferred_currency=account.preferred_currency,
        payment_term_days=account.payment_term_days,
        delivery_terms=account.delivery_terms,
        discount_percent=account.discount_percent,
        account_is_active=account.is_active,
        display_name=customer.display_name,
        company_name=customer.company_name,
        first_name=customer.first_name,
        last_name=customer.last_name,
        kind=customer.kind,
        status=customer.status,
        preferred_locale=customer.preferred_locale,
        primary_contact_name=primary_contact_name,
        primary_contact_email=primary_contact.email if primary_contact is not None else None,
        billing_city=billing_address.city if billing_address is not None else None,
        billing_country_code=(billing_address.country_code if billing_address is not None else None),
        tags=_sorted_tag_names(customer),
        version=customer.version,
    )


@router.get("/", response_model=CustomerListResponse)
async def list_customers(
    business_profile_id: int = Query(gt=0),
    search: str | None = Query(default=None),
    customer_status: CustomerStatus | None = Query(default=None, alias="status"),
    customer_kind: CustomerKind | None = Query(default=None, alias="kind"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    sort: CustomerSortKey = "name",
    direction: CustomerSortDirection = "asc",
    db: AsyncSession = DB_SESSION,
    _: User | None = RequirePermissionIfAuthEnabled(Permission.CUSTOMERS_READ),
) -> CustomerListResponse:
    page = await customer_service.list_customers(
        db,
        business_profile_id=business_profile_id,
        search=search,
        status=customer_status,
        kind=customer_kind,
        limit=limit,
        offset=offset,
        sort=sort,
        direction=direction,
    )
    return CustomerListResponse(
        items=[_serialize_list_item(customer, account) for customer, account in page.rows],
        total=page.total,
        limit=page.limit,
        offset=page.offset,
    )


@router.post("/", response_model=CustomerDetailResponse, status_code=status.HTTP_201_CREATED)
async def create_customer(
    data: CustomerCreate,
    db: AsyncSession = DB_SESSION,
    _: User | None = RequirePermissionIfAuthEnabled(Permission.CUSTOMERS_MANAGE),
) -> CustomerDetailResponse:
    try:
        customer = await _commit_write(
            db,
            customer_service.create_customer(db, data, effective_date=date.today()),
        )
    except OrderDomainError as exc:
        _raise_http_error(exc)
    return _serialize_customer(customer)


@router.post("/tax-decisions/preview", response_model=TaxDecisionResponse)
async def preview_tax_decision(
    data: TaxDecisionRequest,
    _: User | None = RequirePermissionIfAuthEnabled(Permission.COMMERCIAL_DOCUMENTS_DRAFT),
) -> TaxDecisionResponse:
    decision = determine_tax(
        TaxDecisionInput(**data.model_dump()),
        TAX_RULES_2026_1,
    )
    return TaxDecisionResponse.model_validate(decision)


@router.post("/tax-decisions/override", response_model=TaxDecisionResponse)
async def create_tax_override(
    data: TaxOverrideRequest,
    user: User | None = RequirePermissionIfAuthEnabled(Permission.COMMERCIAL_DOCUMENTS_TAX_OVERRIDE),
) -> TaxDecisionResponse:
    decision = determine_tax(
        TaxDecisionInput(**data.facts.model_dump()),
        TAX_RULES_2026_1,
    )
    overridden = override_tax(
        decision,
        TaxOverride(**data.override.model_dump()),
        TaxOverrideActor(user_id=user.id if user is not None else 0, can_override=True),
    )
    return TaxDecisionResponse.model_validate(overridden)


@router.get("/tasks", response_model=CustomerTaskListResponse)
async def list_tasks(
    customer_id: int | None = Query(default=None, gt=0),
    task_status: CustomerTaskStatus | None = Query(default=None, alias="status"),
    task_kind: CustomerTaskKind | None = Query(default=None, alias="kind"),
    search: str | None = Query(default=None),
    due_before: date | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    sort: CustomerTaskSortKey = "due_date",
    direction: CustomerSortDirection = "asc",
    db: AsyncSession = DB_SESSION,
    _: User | None = RequirePermissionIfAuthEnabled(Permission.CUSTOMERS_READ),
) -> CustomerTaskListResponse:
    """Open tasks and follow-ups across customers, for the follow-up surface."""

    try:
        return await customer_file_service.list_customer_tasks(
            db,
            customer_id=customer_id,
            status=task_status,
            kind=task_kind,
            search=search,
            due_before=due_before,
            sort=sort,
            descending=direction == "desc",
            limit=limit,
            offset=offset,
        )
    except OrderDomainError as exc:
        _raise_http_error(exc)


@router.get("/{customer_id}/history", response_model=CustomerHistoryResponse)
async def get_customer_history(
    customer_id: int,
    search: str | None = Query(default=None),
    kinds: str | None = Query(default=None, description="Comma separated: document, order, print_run"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = DB_SESSION,
    _: User | None = RequirePermissionIfAuthEnabled(Permission.CUSTOMERS_READ),
) -> CustomerHistoryResponse:
    """Documents, orders and print runs of one customer, newest first."""

    try:
        wanted = customer_file_service.parse_history_kinds(kinds)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "unknown_history_kind", "message": str(exc)},
        ) from exc

    try:
        return await customer_file_service.list_customer_history(
            db,
            customer_id,
            search=search,
            kinds=wanted,
            limit=limit,
            offset=offset,
        )
    except OrderDomainError as exc:
        _raise_http_error(exc)


@router.get("/{customer_id}/tasks", response_model=CustomerTaskListResponse)
async def list_customer_tasks(
    customer_id: int,
    task_status: CustomerTaskStatus | None = Query(default=None, alias="status"),
    task_kind: CustomerTaskKind | None = Query(default=None, alias="kind"),
    search: str | None = Query(default=None),
    due_before: date | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    sort: CustomerTaskSortKey = "due_date",
    direction: CustomerSortDirection = "asc",
    db: AsyncSession = DB_SESSION,
    _: User | None = RequirePermissionIfAuthEnabled(Permission.CUSTOMERS_READ),
) -> CustomerTaskListResponse:
    try:
        return await customer_file_service.list_customer_tasks(
            db,
            customer_id=customer_id,
            status=task_status,
            kind=task_kind,
            search=search,
            due_before=due_before,
            sort=sort,
            descending=direction == "desc",
            limit=limit,
            offset=offset,
        )
    except OrderDomainError as exc:
        _raise_http_error(exc)


@router.post("/{customer_id}/tasks", response_model=CustomerTaskResponse, status_code=status.HTTP_201_CREATED)
async def create_customer_task(
    customer_id: int,
    data: CustomerTaskCreate,
    db: AsyncSession = DB_SESSION,
    _: User | None = RequirePermissionIfAuthEnabled(Permission.CUSTOMERS_MANAGE),
) -> CustomerTaskResponse:
    try:
        task = await _commit_write(
            db,
            customer_file_service.create_task(db, customer_id, data),
            operation_kind="task",
        )
    except OrderDomainError as exc:
        _raise_http_error(exc)
    return CustomerTaskResponse.model_validate(task)


@router.put("/{customer_id}/tasks/{task_id}", response_model=CustomerTaskResponse)
async def update_customer_task(
    customer_id: int,
    task_id: int,
    data: CustomerTaskUpdate,
    db: AsyncSession = DB_SESSION,
    _: User | None = RequirePermissionIfAuthEnabled(Permission.CUSTOMERS_MANAGE),
) -> CustomerTaskResponse:
    try:
        task = await _commit_write(
            db,
            customer_file_service.update_task(db, customer_id, task_id, data),
            operation_kind="task",
        )
    except OrderDomainError as exc:
        _raise_http_error(exc)
    return CustomerTaskResponse.model_validate(task)


@router.delete("/{customer_id}/tasks/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_customer_task(
    customer_id: int,
    task_id: int,
    db: AsyncSession = DB_SESSION,
    _: User | None = RequirePermissionIfAuthEnabled(Permission.CUSTOMERS_MANAGE),
) -> Response:
    try:
        await _commit_write(
            db,
            customer_file_service.delete_task(db, customer_id, task_id),
            operation_kind="task",
        )
    except OrderDomainError as exc:
        _raise_http_error(exc)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{customer_id}/batch-invoice", response_model=BatchInvoicePreviewResponse)
async def preview_batch_invoice(
    customer_id: int,
    db: AsyncSession = DB_SESSION,
    _: User | None = RequirePermissionIfAuthEnabled(Permission.CUSTOMERS_READ),
) -> BatchInvoicePreviewResponse:
    """The customer's orders and what each of them would add to one invoice."""

    try:
        return await batch_invoice_service.preview_batch_invoice(db, customer_id)
    except OrderDomainError as exc:
        _raise_http_error(exc)


@router.post(
    "/{customer_id}/batch-invoice",
    response_model=BatchInvoiceDraftResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_batch_invoice(
    customer_id: int,
    data: BatchInvoiceCreate,
    request: Request,
    db: AsyncSession = DB_SESSION,
    actor: User | None = RequirePermissionIfAuthEnabled(Permission.COMMERCIAL_DOCUMENTS_DRAFT),
) -> BatchInvoiceDraftResponse:
    """Create one draft invoice out of several orders of this customer.

    Drafting a document is the existing document write, so it is guarded by the
    existing document permission rather than a new one.
    """

    try:
        draft = await batch_invoice_service.create_batch_invoice(db, customer_id, data, actor_id=_actor_id(actor))
        await append_audit(
            db,
            action="create",
            object_type="commercial_document",
            object_id=draft.document_id,
            actor_id=_actor_id(actor),
            reason=None,
            before=None,
            after={
                "technical_status": "draft",
                "origin": "batch_invoice",
                "customer_id": customer_id,
                "order_ids": draft.order_ids,
            },
            correlation_id=_correlation_id(request),
        )
        await db.commit()
    except OrderDomainError as exc:
        await db.rollback()
        _raise_http_error(exc)
    except Exception:
        await db.rollback()
        raise
    return draft


@router.get("/{customer_id}", response_model=CustomerDetailResponse)
async def get_customer(
    customer_id: int,
    db: AsyncSession = DB_SESSION,
    _: User | None = RequirePermissionIfAuthEnabled(Permission.CUSTOMERS_READ),
) -> CustomerDetailResponse:
    try:
        customer = await customer_service.get_customer(db, customer_id)
    except OrderDomainError as exc:
        _raise_http_error(exc)
    return _serialize_customer(customer)


@router.put("/{customer_id}", response_model=CustomerDetailResponse)
async def update_customer(
    customer_id: int,
    data: CustomerUpdate,
    db: AsyncSession = DB_SESSION,
    _: User | None = RequirePermissionIfAuthEnabled(Permission.CUSTOMERS_MANAGE),
) -> CustomerDetailResponse:
    try:
        customer = await _commit_write(
            db,
            customer_service.update_customer(
                db,
                customer_id,
                data,
                effective_date=date.today(),
            ),
        )
    except OrderDomainError as exc:
        _raise_http_error(exc)
    return _serialize_customer(customer)


@router.delete(
    "/{customer_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
async def delete_customer(
    customer_id: int,
    db: AsyncSession = DB_SESSION,
    _: User | None = RequirePermissionIfAuthEnabled(Permission.CUSTOMERS_MANAGE),
) -> Response:
    try:
        await _commit_write(
            db,
            customer_service.delete_customer(db, customer_id),
            operation_kind="delete",
        )
    except OrderDomainError as exc:
        _raise_http_error(exc)
    return Response(status_code=status.HTTP_204_NO_CONTENT)

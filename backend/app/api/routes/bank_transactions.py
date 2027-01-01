"""Bank statement import and payment confirmation for imported entries."""

from __future__ import annotations

from uuid import uuid4

from fastapi import APIRouter, File, HTTPException, Query, Request, UploadFile, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.auth import RequirePermissionIfAuthEnabled
from backend.app.core.database import DB_SESSION
from backend.app.core.permissions import Permission
from backend.app.models.bank_transaction import BankTransaction
from backend.app.models.user import User
from backend.app.schemas.bank_transaction import (
    BankTransactionRead,
    ConfirmBankTransactionCommand,
    StatementImportRead,
)
from backend.app.services.camt import MAX_STATEMENT_BYTES, CamtError, confirm_transaction, import_statement
from backend.app.services.commercial_documents import InvalidDocumentTransition
from backend.app.services.document_audit import append_audit
from backend.app.services.order_errors import ResourceNotFoundError
from backend.app.utils.archive_budget import read_upload_or_http_413

router = APIRouter(prefix="/bank-transactions", tags=["bank-transactions"])


def _correlation_id(request: Request) -> str:
    existing = getattr(request.state, "correlation_id", None) or request.headers.get("X-Correlation-ID")
    if existing and 1 <= len(str(existing)) <= 128:
        return str(existing)
    return str(uuid4())


def _raise_domain_error(error: Exception) -> HTTPException:
    """Answer a refused match with the status its cause deserves.

    A missing invoice is a `404`, a document that cannot take a payment (draft,
    cancelled, wrong type) is a `409`, and an unreadable statement stays a `422`.
    """
    if isinstance(error, ResourceNotFoundError):
        return HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "document_not_found", "message": str(error)},
        )
    if isinstance(error, InvalidDocumentTransition):
        return HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "document_state_conflict", "message": str(error)},
        )
    message = str(error)
    if isinstance(error, CamtError) and "not found" in message:
        code = "bank_transaction_not_found" if "bank transaction" in message.lower() else "document_not_found"
        return HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": code, "message": message},
        )
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail={"code": "bank_statement_invalid", "message": message},
    )


@router.post("/camt", response_model=StatementImportRead, status_code=status.HTTP_201_CREATED)
async def import_camt_statement(
    request: Request,
    file: UploadFile = File(...),
    db: AsyncSession = DB_SESSION,
    actor: User | None = RequirePermissionIfAuthEnabled(Permission.PAYMENTS_MANAGE),
) -> StatementImportRead:
    """Read a CAMT statement and propose a match for every credit.

    The import only prepares decisions: an entry becomes a payment when its
    match is confirmed, and an entry without a match stays visible.
    """
    content = await read_upload_or_http_413(file, max_bytes=MAX_STATEMENT_BYTES)
    try:
        transactions, duplicates = await import_statement(
            db,
            content=content,
            filename=file.filename,
            actor_id=actor.id if actor is not None else None,
        )
        proposed = [item for item in transactions if item.status == "proposed"]
        await append_audit(
            db,
            action="import_bank_statement",
            object_type="bank_statement",
            object_id=transactions[0].id if transactions else 0,
            actor_id=actor.id if actor is not None else None,
            reason=None,
            before=None,
            after={
                "imported": len(transactions),
                "duplicates": duplicates,
                "proposed": len(proposed),
                "filename": file.filename,
            },
            correlation_id=_correlation_id(request),
        )
        await db.commit()
    except (CamtError, ResourceNotFoundError, InvalidDocumentTransition) as error:
        await db.rollback()
        raise _raise_domain_error(error) from error
    except Exception:
        await db.rollback()
        raise
    return StatementImportRead(
        imported=len(transactions),
        duplicates=duplicates,
        proposed=len(proposed),
        unmatched=len(transactions) - len(proposed),
        transactions=[BankTransactionRead.model_validate(item) for item in transactions],
    )


@router.get("", response_model=list[BankTransactionRead])
async def list_bank_transactions(
    entry_status: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = DB_SESSION,
    _: User | None = RequirePermissionIfAuthEnabled(Permission.PAYMENTS_READ),
) -> list[BankTransactionRead]:
    """List imported entries, including the ones that found no invoice."""
    statement = select(BankTransaction).order_by(BankTransaction.booked_on.desc(), BankTransaction.id.desc())
    if entry_status is not None:
        statement = statement.where(BankTransaction.status == entry_status)
    rows = (await db.scalars(statement.offset(offset).limit(limit))).all()
    return [BankTransactionRead.model_validate(row) for row in rows]


@router.get("/{transaction_id}", response_model=BankTransactionRead)
async def get_bank_transaction(
    transaction_id: int,
    db: AsyncSession = DB_SESSION,
    _: User | None = RequirePermissionIfAuthEnabled(Permission.PAYMENTS_READ),
) -> BankTransactionRead:
    """One imported entry, so an old decision stays reachable."""
    transaction = await db.get(BankTransaction, transaction_id)
    if transaction is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "bank_transaction_not_found", "message": "The bank transaction was not found"},
        )
    return BankTransactionRead.model_validate(transaction)


@router.post("/{transaction_id}/confirm", response_model=BankTransactionRead)
async def confirm_bank_transaction(
    transaction_id: int,
    command: ConfirmBankTransactionCommand,
    request: Request,
    db: AsyncSession = DB_SESSION,
    actor: User | None = RequirePermissionIfAuthEnabled(Permission.PAYMENTS_MANAGE),
) -> BankTransactionRead:
    """Record the payment of a confirmed match; this is the only posting step."""
    try:
        transaction, document = await confirm_transaction(
            db,
            transaction_id,
            document_id=command.document_id,
            paid_on=command.paid_on,
            note=command.note,
            actor_id=actor.id if actor is not None else None,
        )
        await append_audit(
            db,
            action="confirm_bank_transaction",
            object_type="bank_transaction",
            object_id=transaction.id,
            actor_id=actor.id if actor is not None else None,
            reason=command.note,
            before=None,
            after={
                "document_id": document.id,
                "amount": str(transaction.amount),
                "payment_id": transaction.payment_id,
                "booked_on": transaction.booked_on.isoformat(),
            },
            correlation_id=_correlation_id(request),
        )
        await db.commit()
        return BankTransactionRead.model_validate(transaction)
    except (CamtError, ResourceNotFoundError, InvalidDocumentTransition) as error:
        await db.rollback()
        raise _raise_domain_error(error) from error
    except Exception:
        await db.rollback()
        raise


__all__ = ["router"]

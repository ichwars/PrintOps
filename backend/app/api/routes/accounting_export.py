"""Download the accounting export: one file for documents, one for payments."""

from __future__ import annotations

from datetime import date, datetime, timezone

from fastapi import APIRouter, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.auth import RequirePermissionIfAuthEnabled
from backend.app.core.database import DB_SESSION
from backend.app.core.permissions import Permission
from backend.app.models.user import User
from backend.app.services.accounting_export import (
    DOCUMENT_COLUMNS,
    PAYMENT_COLUMNS,
    document_rows,
    payment_rows,
    render_csv,
)

router = APIRouter(prefix="/accounting-export", tags=["accounting-export"])


def _download(content: bytes, stem: str) -> Response:
    """Answer with a CSV attachment whose name cannot collide in the download folder."""
    filename = f"printops_{stem}_{datetime.now(timezone.utc).strftime('%Y%m%d')}.csv"
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/documents.csv")
async def export_documents(
    from_date: date | None = None,
    to_date: date | None = None,
    business_profile_id: int | None = Query(default=None, gt=0),
    db: AsyncSession = DB_SESSION,
    _: User | None = RequirePermissionIfAuthEnabled(Permission.COMMERCIAL_DOCUMENTS_READ, Permission.PAYMENTS_READ),
) -> Response:
    """Every document of the period that reached the books, with what was paid.

    A cancelled invoice stays in the file next to the reversal it produced, so
    a cancellation nets to zero instead of turning into a negative amount. The
    open column is the same figure the open-items list shows, so an exported
    file and the list in the app cannot tell different stories.
    """
    rows = await document_rows(
        db,
        from_date=from_date,
        to_date=to_date,
        business_profile_id=business_profile_id,
    )
    return _download(render_csv(DOCUMENT_COLUMNS, rows), "belege")


@router.get("/payments.csv")
async def export_payments(
    from_date: date | None = None,
    to_date: date | None = None,
    business_profile_id: int | None = Query(default=None, gt=0),
    db: AsyncSession = DB_SESSION,
    _: User | None = RequirePermissionIfAuthEnabled(Permission.COMMERCIAL_DOCUMENTS_READ, Permission.PAYMENTS_READ),
) -> Response:
    """Every recorded payment of the period, with the bank entry that produced it.

    Payments carry money that moved, so this surface needs the payment
    permission on top of reading documents.
    """
    rows = await payment_rows(
        db,
        from_date=from_date,
        to_date=to_date,
        business_profile_id=business_profile_id,
    )
    return _download(render_csv(PAYMENT_COLUMNS, rows), "zahlungen")


__all__ = ["router"]

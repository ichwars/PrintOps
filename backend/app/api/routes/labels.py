"""Spool label printing routes (#809).

Two endpoints, one per inventory backend:

- ``POST /inventory/labels``  — local-DB spools
- ``POST /spoolman/labels``   — Spoolman-backed spools

Both accept ``{spool_ids: [int], template: str}`` and return a PDF stream.
The QR code on each label deep-links to ``/inventory?spool=<id>`` so a phone
scan jumps straight back into PrintOps at that spool's row.
"""

from __future__ import annotations

import asyncio
import io
import logging
import zipfile
from datetime import datetime
from typing import Annotated, Literal
from unicodedata import normalize

from fastapi import APIRouter, HTTPException, Path as ApiPath, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from backend.app.api.routes import label_templates, spool_label_scan
from backend.app.api.routes._spoolman_helpers import _map_spoolman_spool
from backend.app.api.routes.settings import get_setting
from backend.app.core.auth import (
    RequirePermission,
    RequirePermissionIfAuthEnabled,
    allowed_printer_ids_for_user,
    is_auth_enabled,
)
from backend.app.core.database import DB_SESSION
from backend.app.core.permissions import Permission
from backend.app.models.project import Project
from backend.app.models.small_part import SmallPart
from backend.app.models.spool import Spool
from backend.app.models.user import User
from backend.app.schemas.label_template import SheetLayoutSpec
from backend.app.services import brother_ql
from backend.app.services.filament_sku_identity import resolve_material_numbers
from backend.app.services.label_renderer import (
    DEFAULT_LABEL_FIELDS,
    LabelData,
    LabelField,
    LabelLayout,
    TemplateName,
    get_sheet_capacity,
    pdf_to_pngs,
    render_label_preview_pdf,
    render_labels,
    validate_start_position,
)
from backend.app.services.project_label_font import PROJECT_LABEL_FONT, supports_project_label_name
from backend.app.services.spoolman import get_spoolman_client
from backend.app.utils.http import build_content_disposition

logger = logging.getLogger(__name__)

router = APIRouter(tags=["labels"])

router.include_router(label_templates.router)
router.include_router(spool_label_scan.router)

# Cap how many labels can be requested in one go. Sane upper bound for the
# largest realistic batch (an Avery sheet at 30/page × ~10 pages).
MAX_LABELS_PER_REQUEST = 500
MAX_PNG_SHEET_PAGES_X_DPI = 15_000


class LabelGeometryOptions(BaseModel):
    template: TemplateName | Literal["custom"]
    layout: SheetLayoutSpec | None = None
    start_position: int = Field(default=1, ge=1, strict=True)

    @model_validator(mode="after")
    def valid_sheet_position(self):
        if (self.template == "custom") != (self.layout is not None):
            raise ValueError("A layout is required only for a custom sheet")
        validate_start_position(self.resolved_layout(), self.start_position)
        return self

    def resolved_layout(self) -> LabelLayout:
        if self.template == "custom":
            if self.layout is None:
                raise ValueError("A custom sheet needs a layout")
            return self.layout.to_layout()
        return self.template


class LabelRenderOptions(LabelGeometryOptions):
    # Black-and-white thermal printers: drop the colour swatch (prints as a
    # muddy grey block) and widen the text column instead (#1870).
    monochrome: bool = False
    fields: list[LabelField] | None = Field(default=None, max_length=12)
    format: Literal["pdf", "png"] = "pdf"
    dpi: Literal[203, 300, 600] = 300


class LabelRequest(LabelRenderOptions):
    spool_ids: list[int] = Field(..., min_length=1, max_length=MAX_LABELS_PER_REQUEST)


class SmallPartLabelRequest(LabelRenderOptions):
    small_part_ids: list[int] = Field(..., min_length=1, max_length=MAX_LABELS_PER_REQUEST)


class ProjectLabelRequest(LabelGeometryOptions):
    copies: int = Field(default=1, ge=1, le=MAX_LABELS_PER_REQUEST, strict=True)


class DirectLabelOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    length_mm: int | None = Field(
        default=None,
        ge=brother_ql.MIN_CONTINUOUS_LENGTH_MM,
        le=brother_ql.MAX_CONTINUOUS_LENGTH_MM,
        strict=True,
    )


class DirectSpoolLabelRequest(DirectLabelOptions):
    spool_ids: list[int] = Field(min_length=1, max_length=brother_ql.MAX_DIRECT_LABELS)
    fields: list[LabelField] | None = Field(default=None, max_length=12)


class DirectProjectLabelRequest(DirectLabelOptions):
    copies: int = Field(default=1, ge=1, le=brother_ql.MAX_DIRECT_LABELS, strict=True)


class DirectLabelResult(BaseModel):
    submitted: int
    confirmed: int


async def _require_brother_printer(db: AsyncSession, user: User | None) -> brother_ql.Printer:
    if user is None or allowed_printer_ids_for_user(user) is not None:
        raise HTTPException(403, "printer_scope")
    printer = brother_ql.configured_printer()
    if printer is None or not await is_auth_enabled(db):
        raise HTTPException(409, "disabled")
    return printer


async def _print_direct_labels(
    printer: brother_ql.Printer,
    body: DirectLabelOptions,
    labels: list[LabelData],
    fields: frozenset[LabelField],
) -> DirectLabelResult:
    if printer.media.length_mm and body.length_mm is not None:
        raise HTTPException(422, "fixed_length")
    length = body.length_mm or printer.media.length_mm or brother_ql.DEFAULT_LENGTH_MM
    try:
        confirmed = await brother_ql.print_labels(printer, length, labels, fields)
    except brother_ql.PrinterError as exc:
        status = 409 if exc.code in ("busy", "wrong_media", "wrong_model") else 502
        raise HTTPException(status, exc.code) from exc
    return DirectLabelResult(submitted=len(labels), confirmed=confirmed)


def _split_extra_colors(raw: str | None) -> list[str] | None:
    """Parse ``Spool.extra_colors`` (comma-separated hex tokens) into a list."""
    if not raw:
        return None
    parts = [p.strip().lstrip("#") for p in raw.split(",") if p.strip()]
    return parts or None


async def _resolve_deeplink_base(request: Request, db: AsyncSession) -> str:
    """Where the QR codes should point. Prefers `external_url` when set so a
    phone scan reaches the user's public PrintOps URL rather than an internal
    address; falls back to the request's own scheme+host when no setting is
    configured.
    """
    external = (await get_setting(db, "external_url") or "").strip().rstrip("/")
    if external:
        return external
    return f"{request.url.scheme}://{request.url.netloc}"


def _spool_to_label_data(spool: Spool, deeplink_base: str, *, material_number: str | None = None) -> LabelData:
    name = spool.color_name or spool.slicer_filament_name or f"{spool.brand or ''} {spool.material}".strip()
    return LabelData(
        spool_id=spool.id,
        name=name or spool.material,
        material=spool.material,
        brand=spool.brand,
        subtype=spool.subtype,
        rgba=spool.rgba,
        extra_colors=_split_extra_colors(spool.extra_colors),
        storage_location=getattr(spool, "storage_location", None),
        deeplink_url=f"{deeplink_base}/inventory?spool={spool.id}&source=inventory",
        material_number=material_number,
        nozzle_temp_min=spool.nozzle_temp_min,
        nozzle_temp_max=spool.nozzle_temp_max,
        label_weight=spool.label_weight,
        note=spool.note,
        added=spool.created_at.date() if spool.created_at else None,
    )


def _spoolman_dict_to_label_data(s: dict, deeplink_base: str, *, material_number: str | None = None) -> LabelData:
    """Reuse the same native Spoolman values and identity as the inventory."""
    mapped = _map_spoolman_spool(s)
    multi_colors = (s.get("filament") or {}).get("multi_color_hexes")
    extra_colors = _split_extra_colors(multi_colors) if isinstance(multi_colors, str) else None
    if isinstance(multi_colors, list):
        extra_colors = [str(color).strip().lstrip("#") for color in multi_colors if str(color).strip()] or None
    added = None
    registered = mapped.get("created_at")
    if isinstance(registered, str):
        try:
            added = datetime.fromisoformat(registered).date()
        except ValueError:
            pass
    return LabelData(
        spool_id=mapped["id"],
        name=mapped.get("slicer_filament_name") or mapped["material"] or "Spool",
        material=mapped["material"],
        brand=mapped["brand"],
        subtype=mapped["subtype"],
        rgba=mapped["rgba"],
        extra_colors=extra_colors,
        storage_location=mapped.get("storage_location"),
        deeplink_url=f"{deeplink_base}/inventory?spool={mapped['id']}&source=spoolman",
        material_number=material_number,
        label_weight=mapped["label_weight"],
        note=mapped.get("note"),
        nozzle_temp_min=mapped.get("nozzle_temp_min"),
        nozzle_temp_max=mapped.get("nozzle_temp_max"),
        added=added,
    )


def _small_part_to_label_data(part: SmallPart, deeplink_base: str) -> LabelData:
    category = part.category.name if part.category else "Material"
    storage_location = getattr(part.location, "name", None)
    return LabelData(
        spool_id=part.id,
        name=part.name,
        material=category,
        brand=part.sku,
        subtype=part.unit.label if part.unit else part.unit_code,
        rgba=None,
        extra_colors=None,
        storage_location=storage_location,
        deeplink_url=f"{deeplink_base}/warehouse/parts?part={part.id}",
        material_number=part.sku,
    )


def _stream_pdf(pdf: bytes, filename: str) -> StreamingResponse:
    return StreamingResponse(
        io.BytesIO(pdf),
        media_type="application/pdf",
        headers={
            "Content-Disposition": build_content_disposition(filename, disposition="inline"),
            "Content-Length": str(len(pdf)),
            # PDFs are deterministic per request; tell the browser not to cache
            # so re-printing after edits picks up the new data.
            "Cache-Control": "no-store",
        },
    )


def _validate_png_sheet_size(body: LabelRenderOptions, label_count: int, request: Request) -> None:
    if body.format != "png" or request.url.path.endswith("/preview"):
        return
    capacity = get_sheet_capacity(body.resolved_layout())
    if capacity is None:
        return
    pages = (label_count + body.start_position + capacity - 2) // capacity
    limit = MAX_PNG_SHEET_PAGES_X_DPI // body.dpi
    if pages > limit:
        raise HTTPException(422, f"PNG export allows up to {limit} sheet pages at {body.dpi} dpi")


async def _label_response(
    body: LabelRenderOptions, data_list: list[LabelData], request: Request, prefix: str
) -> StreamingResponse:
    fields = DEFAULT_LABEL_FIELDS if body.fields is None else frozenset(body.fields)
    preview = request.url.path.endswith("/preview")
    layout = body.resolved_layout()

    def render():
        if preview:
            pdf = render_label_preview_pdf(layout, data_list[0], monochrome=body.monochrome, fields=fields)
            return pdf_to_pngs(pdf, body.dpi)[0], "image/png", f"{prefix}-preview.png"
        pdf = render_labels(
            layout, data_list, monochrome=body.monochrome, start_position=body.start_position, fields=fields
        )
        if body.format == "pdf":
            return pdf, "application/pdf", f"{prefix}-{body.template}.pdf"
        pngs = pdf_to_pngs(pdf, body.dpi)
        if len(pngs) == 1:
            return pngs[0], "image/png", f"{prefix}-{body.template}.png"
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_STORED) as archive:
            for index, png in enumerate(pngs, 1):
                archive.writestr(f"label-{index}.png", png)
        return output.getvalue(), "application/zip", f"{prefix}-{body.template}.zip"

    try:
        payload, media_type, filename = await asyncio.to_thread(render)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return StreamingResponse(
        io.BytesIO(payload),
        media_type=media_type,
        headers={
            "Content-Disposition": build_content_disposition(
                filename, disposition="inline" if media_type == "application/pdf" else "attachment"
            ),
            "Content-Length": str(len(payload)),
            "Cache-Control": "no-store",
        },
    )


@router.post("/inventory/labels/preview")
@router.post("/inventory/labels")
async def render_local_inventory_labels(
    body: LabelRequest,
    request: Request,
    db: AsyncSession = DB_SESSION,
    _: User | None = RequirePermissionIfAuthEnabled(Permission.INVENTORY_READ),
) -> StreamingResponse:
    """Render labels for spools in the local inventory."""
    _validate_png_sheet_size(body, len(set(body.spool_ids)), request)
    data_list = await _local_spool_label_data(body.spool_ids, request, db)
    return await _label_response(body, data_list, request, "printops-labels")


async def _local_spool_label_data(spool_ids: list[int], request: Request, db: AsyncSession) -> list[LabelData]:
    result = await db.execute(select(Spool).where(Spool.id.in_(spool_ids)))
    spools = list(result.scalars().all())

    found_ids = {s.id for s in spools}
    missing = [sid for sid in spool_ids if sid not in found_ids]
    if missing:
        raise HTTPException(404, f"Spool(s) not found: {missing}")

    # Preserve caller's order so a sheet or printer job matches the on-screen list.
    ordered = sorted(spools, key=lambda s: spool_ids.index(s.id))
    deeplink_base = await _resolve_deeplink_base(request, db)
    material_numbers = await resolve_material_numbers(db, ordered)
    return [_spool_to_label_data(s, deeplink_base, material_number=material_numbers[s.id]) for s in ordered]


@router.post("/small-parts/labels/preview")
@router.post("/small-parts/labels")
async def render_small_part_labels(
    body: SmallPartLabelRequest,
    request: Request,
    db: AsyncSession = DB_SESSION,
    _: User | None = RequirePermissionIfAuthEnabled(Permission.INVENTORY_READ),
) -> StreamingResponse:
    """Render labels for stocked material in the small-parts warehouse."""
    _validate_png_sheet_size(body, len(set(body.small_part_ids)), request)
    result = await db.execute(
        select(SmallPart)
        .where(SmallPart.id.in_(body.small_part_ids))
        .options(selectinload(SmallPart.category), selectinload(SmallPart.unit), selectinload(SmallPart.location))
    )
    parts = list(result.scalars().all())

    found_ids = {part.id for part in parts}
    missing = [part_id for part_id in body.small_part_ids if part_id not in found_ids]
    if missing:
        raise HTTPException(404, f"Material(s) not found: {missing}")

    ordered = sorted(parts, key=lambda part: body.small_part_ids.index(part.id))

    deeplink_base = await _resolve_deeplink_base(request, db)
    data_list = [_small_part_to_label_data(part, deeplink_base) for part in ordered]

    return await _label_response(body, data_list, request, "printops-material-labels")


@router.post("/projects/{project_id}/label")
async def render_project_label(
    project_id: Annotated[int, ApiPath(gt=0, le=2**31 - 1)],
    body: ProjectLabelRequest,
    request: Request,
    db: AsyncSession = DB_SESSION,
    _: User | None = RequirePermissionIfAuthEnabled(Permission.PROJECTS_READ),
) -> StreamingResponse:
    """Render the project's name and QR link in an existing label size."""
    data = await _project_label_data(project_id, request, db)
    options = LabelRenderOptions(
        template=body.template,
        layout=body.layout,
        start_position=body.start_position,
        monochrome=True,
        fields=sorted(_PROJECT_LABEL_FIELDS),
    )
    return await _label_response(options, [data] * body.copies, request, "printops-project-label")


_PROJECT_LABEL_FIELDS: frozenset[LabelField] = frozenset({"name", "qr"})


async def _project_label_data(project_id: int, request: Request, db: AsyncSession) -> LabelData:
    name = await db.scalar(select(Project.name).where(Project.id == project_id))
    if name is None:
        raise HTTPException(404, "Project not found")
    name = normalize("NFC", name)
    if not supports_project_label_name(name):
        raise HTTPException(422, "The project label font does not support all characters in this project name")

    base = await _resolve_deeplink_base(request, db)
    return LabelData(project_id, name, "", deeplink_url=f"{base}/projects/{project_id}", name_font=PROJECT_LABEL_FONT)


@router.post("/spoolman/labels/preview")
@router.post("/spoolman/labels")
async def render_spoolman_labels(
    body: LabelRequest,
    request: Request,
    db: AsyncSession = DB_SESSION,
    _: User | None = RequirePermissionIfAuthEnabled(Permission.INVENTORY_READ),
) -> StreamingResponse:
    """Render labels for spools tracked in Spoolman.

    Fetch active and archived spools once, then select the requested IDs.
    This avoids one remote request per label and supports archived selections.
    """
    _validate_png_sheet_size(body, len(body.spool_ids), request)
    data_list = await _spoolman_label_data(body.spool_ids, request, db)
    return await _label_response(body, data_list, request, "printops-labels-spoolman")


async def _spoolman_label_data(spool_ids: list[int], request: Request, db: AsyncSession) -> list[LabelData]:
    spoolman_on = (await get_setting(db, "spoolman_enabled") or "").lower() == "true"
    if not spoolman_on:
        raise HTTPException(400, "Spoolman integration is not enabled")

    client = await get_spoolman_client()
    if client is None or not client.is_connected:
        raise HTTPException(503, "Spoolman not reachable")

    try:
        all_spools = await client.get_all_spools(allow_archived=True)
    except Exception as exc:
        logger.warning("Spoolman fetch failed during label render: %s", exc)
        raise HTTPException(502, "Failed to fetch spools from Spoolman") from exc

    by_id = {int(s.get("id", 0)): s for s in all_spools if s.get("id") is not None}
    missing = [sid for sid in spool_ids if sid not in by_id]
    if missing:
        raise HTTPException(404, f"Spool(s) not found in Spoolman: {missing}")

    deeplink_base = await _resolve_deeplink_base(request, db)
    material_numbers = await resolve_material_numbers(db, [_map_spoolman_spool(by_id[sid]) for sid in spool_ids])
    return [
        _spoolman_dict_to_label_data(by_id[sid], deeplink_base, material_number=material_numbers[sid])
        for sid in spool_ids
    ]


@router.post("/inventory/labels/brother-ql")
async def print_local_spool_labels(
    body: DirectSpoolLabelRequest,
    request: Request,
    db: AsyncSession = DB_SESSION,
    user: User | None = RequirePermission(Permission.INVENTORY_READ, Permission.INVENTORY_UPDATE),
) -> DirectLabelResult:
    printer = await _require_brother_printer(db, user)
    labels = await _local_spool_label_data(body.spool_ids, request, db)
    fields = DEFAULT_LABEL_FIELDS if body.fields is None else frozenset(body.fields)
    return await _print_direct_labels(printer, body, labels, fields)


@router.post("/spoolman/labels/brother-ql")
async def print_spoolman_labels(
    body: DirectSpoolLabelRequest,
    request: Request,
    db: AsyncSession = DB_SESSION,
    user: User | None = RequirePermission(Permission.INVENTORY_READ, Permission.INVENTORY_UPDATE),
) -> DirectLabelResult:
    printer = await _require_brother_printer(db, user)
    labels = await _spoolman_label_data(body.spool_ids, request, db)
    fields = DEFAULT_LABEL_FIELDS if body.fields is None else frozenset(body.fields)
    return await _print_direct_labels(printer, body, labels, fields)


@router.post("/projects/{project_id}/label/brother-ql")
async def print_project_label(
    project_id: Annotated[int, ApiPath(gt=0, le=2**31 - 1)],
    body: DirectProjectLabelRequest,
    request: Request,
    db: AsyncSession = DB_SESSION,
    user: User | None = RequirePermission(Permission.PROJECTS_READ, Permission.PROJECTS_UPDATE),
) -> DirectLabelResult:
    printer = await _require_brother_printer(db, user)
    data = await _project_label_data(project_id, request, db)
    return await _print_direct_labels(printer, body, [data] * body.copies, _PROJECT_LABEL_FIELDS)


@router.post("/settings/label-printer/test")
async def test_brother_label_printer(
    body: DirectLabelOptions,
    db: AsyncSession = DB_SESSION,
    user: User | None = RequirePermission(Permission.SETTINGS_UPDATE),
) -> DirectLabelResult:
    printer = await _require_brother_printer(db, user)
    test_label = LabelData(spool_id=0, name="PrintOps", material=printer.media.model, brand=printer.media_name)
    return await _print_direct_labels(printer, body, [test_label], frozenset({"name", "material", "brand"}))

"""MakerWorld integration routes.

User pastes a MakerWorld URL → PrintOps resolves it → shows plate list →
one-click import/print. The URL-paste flow covers the actual discovery
pattern (Reddit/YouTube/shared links) without needing to replicate
MakerWorld's whole search UI.

Search/browse endpoints are intentionally NOT exposed: the public-facing
``design/search`` endpoint returns empty results from server-originated
requests (see memory/makerworld-integration.md for the investigation).
"""

from __future__ import annotations

import logging
import os
from collections.abc import Sequence
from urllib.parse import unquote

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.routes.cloud import get_stored_token, resolve_api_key_cloud_owner
from backend.app.api.routes.library import save_3mf_bytes_to_library
from backend.app.core.auth import RequirePermissionIfAuthEnabled, is_auth_enabled, resolve_optional_api_key
from backend.app.core.database import DB_SESSION
from backend.app.core.permissions import Permission
from backend.app.core.row_visibility import library_read_criteria, resolve_row_visibility
from backend.app.models.api_key import APIKey
from backend.app.models.library import LibraryFile, LibraryFolder
from backend.app.models.user import User
from backend.app.schemas.makerworld import (
    MakerWorldImportRequest,
    MakerWorldImportResponse,
    MakerWorldLibraryStatusRequest,
    MakerWorldLibraryStatusResponse,
    MakerWorldRecentImport,
    MakerWorldResolvedModel,
    MakerWorldResolveRequest,
    MakerWorldStatus,
)
from backend.app.services.makerworld import (
    MakerWorldAuthError,
    MakerWorldError,
    MakerWorldForbiddenError,
    MakerWorldNotFoundError,
    MakerWorldUnavailableError,
    MakerWorldUrlError,
    model_id_from_source_url,
)
from backend.app.services.model_providers.base import ModelProvider
from backend.app.services.model_providers.catalog import model_providers

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/makerworld", tags=["makerworld"])

_SOURCE_TYPE = "makerworld"


async def _get_makerworld_token(db: AsyncSession, user: User | None) -> str | None:
    """Read global credentials only while auth is disabled.

    A key without cloud scope has no resolved owner. Retained global Settings
    credentials must never substitute for that missing authorized identity.
    """
    if user is None and await is_auth_enabled(db):
        return None
    token, _email, _region = await get_stored_token(db, user)
    return token


async def _build_service(db: AsyncSession, user: User | None) -> ModelProvider:
    """Construct a per-request model provider seeded with the caller's
    stored Bambu Cloud bearer token when available.

    Mirrors ``cloud.build_authenticated_cloud`` — the token is entirely
    optional; anonymous calls (metadata, URL resolution) still work.
    """
    token = await _get_makerworld_token(db, user)
    return model_providers.for_source(_SOURCE_TYPE).create(auth_token=token)


def _canonical_url(model_id: int, profile_id: int | None = None) -> str:
    """Build a stable source_url we use for dedupe.

    Dedupe is keyed per *plate* (profile) rather than per model, since the
    ``/iot-service/.../profile/{profileId}`` download returns a specific
    plate — not the full multi-plate zip — so two different plates of the
    same design should become two separate library entries. Canonical
    shape uses the locale-free path with the ``#profileId-`` fragment so
    all URL variants of the same plate still collapse (e.g. ``/en/models/
    123-slug?from=search#profileId-456`` and ``/de/models/123#profileId-
    456`` both map to ``https://makerworld.com/models/123#profileId-
    456``). Plate-less imports (legacy or whole-design) keep the old
    model-only shape for backwards compatibility with existing rows.
    """
    if profile_id:
        return f"https://makerworld.com/models/{model_id}#profileId-{profile_id}"
    return f"https://makerworld.com/models/{model_id}"


def _source_url_matches_model(model_id: int):
    """SQL predicate for every library row sourced from one MakerWorld model.

    Covers the legacy whole-model canonical URL (``…/models/{id}``) and every
    per-plate URL (``…/models/{id}#profileId-{pid}``). ``resolve`` and
    ``library-status`` share this predicate so membership can never drift
    between the two endpoints. The exact ``==`` plus the ``#profileId-``
    suffix also keep prefix siblings (``140037`` vs ``1400373``) apart.
    """
    model_prefix = _canonical_url(model_id)
    return (LibraryFile.source_url == model_prefix) | (LibraryFile.source_url.like(f"{model_prefix}#profileId-%"))


def _library_status_map(model_ids: list[int], rows: Sequence[tuple[int, str | None]]) -> dict[str, list[int]]:
    """Group ``(library_file_id, source_url)`` rows under their model IDs.

    Every requested ID appears in the result (empty list when nothing
    matches); duplicate request IDs collapse to one key.
    """
    by_model: dict[str, list[int]] = {str(mid): [] for mid in dict.fromkeys(model_ids)}
    for file_id, source_url in rows:
        model_id = model_id_from_source_url(source_url)
        if model_id is not None and str(model_id) in by_model:
            by_model[str(model_id)].append(file_id)
    return by_model


def _map_service_error(exc: MakerWorldError) -> HTTPException:
    """Translate service exceptions into HTTP responses."""
    if isinstance(exc, MakerWorldUrlError):
        return HTTPException(status_code=400, detail=str(exc))
    if isinstance(exc, MakerWorldAuthError):
        return HTTPException(status_code=401, detail=str(exc))
    if isinstance(exc, MakerWorldForbiddenError):
        # 403 forwards MakerWorld's own refusal message (content-gated,
        # region-locked, requires points, etc.) — UI surfaces it verbatim.
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, MakerWorldNotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, MakerWorldUnavailableError):
        return HTTPException(status_code=502, detail=str(exc))
    return HTTPException(status_code=500, detail=f"MakerWorld error: {exc}")


@router.get("/thumbnail")
async def proxy_thumbnail(
    url: str = Query(..., description="MakerWorld CDN image URL (makerworld.bblmw.com or public-cdn.bblmw.com)"),
):
    """Proxy a MakerWorld CDN thumbnail.

    The SPA's ``img-src`` CSP only allows ``'self' data: blob:`` — hotlinking
    from makerworld.bblmw.com is blocked. This endpoint refetches the image
    server-side and returns it with a long cache window.

    **Unauthenticated on purpose**: ``<img>`` tags can't send Authorization
    headers, so requiring a Bearer token here would break the whole feature
    (browsers would get 401 on every image, rendering as broken-image
    placeholders). The thumbnails being proxied are MakerWorld's *public*
    CDN — any visitor to makerworld.com can fetch them without auth — so no
    data is exposed. The SSRF guard inside ``fetch_thumbnail`` restricts
    the upstream host to the MakerWorld CDN allowlist, so this can't be
    abused as a generic open proxy.

    URLs are content-addressable (filename contains a hash), so the
    aggressive ``immutable`` cache-control is safe.
    """
    service = model_providers.for_source(_SOURCE_TYPE).create()
    try:
        payload, content_type = await service.fetch_thumbnail(url)
    except MakerWorldError as exc:
        raise _map_service_error(exc) from exc
    finally:
        await service.close()

    return Response(
        content=payload,
        media_type=content_type,
        headers={
            "Cache-Control": "public, max-age=86400, immutable",
        },
    )


@router.get("/status", response_model=MakerWorldStatus)
async def get_status(
    db: AsyncSession = DB_SESSION,
    current_user: User | None = RequirePermissionIfAuthEnabled(Permission.MAKERWORLD_VIEW),
    api_key_cloud_owner: User | None = Depends(resolve_api_key_cloud_owner),
):
    """Report whether the caller can import 3MFs (needs a Bambu Cloud token).

    API-keyed callers (which return None from ``current_user``) get the
    owner User via ``resolve_api_key_cloud_owner`` when the key carries the
    cloud-access scope, so ``has_cloud_token`` reflects the owning user's
    stored token rather than always reporting ``False`` (#1777, same shape
    as the cloud-presets fix in #1182).
    """
    cloud_token_user = current_user or api_key_cloud_owner
    token = await _get_makerworld_token(db, cloud_token_user)
    has_token = bool(token)
    descriptor = model_providers.for_source(_SOURCE_TYPE).descriptor
    return MakerWorldStatus(
        has_cloud_token=has_token,
        can_download=has_token if descriptor.download_requires_token else True,
    )


@router.post("/resolve", response_model=MakerWorldResolvedModel)
async def resolve_url(
    body: MakerWorldResolveRequest,
    db: AsyncSession = DB_SESSION,
    current_user: User | None = RequirePermissionIfAuthEnabled(Permission.MAKERWORLD_VIEW),
    api_key_cloud_owner: User | None = Depends(resolve_api_key_cloud_owner),
    api_key: APIKey | None = Depends(resolve_optional_api_key),
):
    """Resolve a MakerWorld URL to full model metadata + plate list.

    The response also tells the caller which (if any) LibraryFile rows already
    exist for the same model URL, so the UI can show an "Already imported"
    badge and skip a redundant download.
    """
    try:
        provider = model_providers.for_url(body.url)
        model_id, profile_id = provider.parse_url(body.url)
    except MakerWorldError as exc:
        raise _map_service_error(exc) from exc

    # API-keyed callers carry identity on the key, not in current_user — see
    # the /status handler comment and #1777 / #1182.
    cloud_token_user = current_user or api_key_cloud_owner
    service = await _build_service(db, cloud_token_user)
    try:
        design = await service.get_design(model_id)
        instances_envelope = await service.get_design_instances(model_id)
    except MakerWorldError as exc:
        raise _map_service_error(exc) from exc
    finally:
        await service.close()

    # MakerWorld's instances payload is ``{"total": N, "hits": [...]}``; callers
    # only care about the hits, and we normalise the null case to an empty list
    # so the frontend doesn't have to handle null vs [] both ways.
    instances = instances_envelope.get("hits") or []
    if not isinstance(instances, list):
        instances = []

    # /instances/hits omits the per-instance printer compatibility info that
    # /design.instances[].extention.modelInfo carries (compatibility +
    # otherCompatibility). Merge it in so the frontend can show "this
    # instance was sliced for A1" + "also marked compatible with: H2D, P1S,
    # …" before the user picks one — without that, every instance row looks
    # identical in the UI and users blindly pick the first one regardless of
    # whether it matches their printer.
    design_instances = design.get("instances") or []
    if isinstance(design_instances, list):
        compat_by_id = {}
        for di in design_instances:
            if not isinstance(di, dict):
                continue
            iid = di.get("id")
            if iid is None:
                continue
            ext = (di.get("extention") or {}).get("modelInfo") or {}
            compat_by_id[iid] = {
                "compatibility": ext.get("compatibility"),
                "otherCompatibility": ext.get("otherCompatibility"),
            }
        for inst in instances:
            if not isinstance(inst, dict):
                continue
            iid = inst.get("id")
            extra = compat_by_id.get(iid)
            if extra:
                inst["compatibility"] = extra["compatibility"]
                inst["otherCompatibility"] = extra["otherCompatibility"]

    # Find every library row whose source_url is either the model-level
    # canonical URL (legacy whole-model imports) or any plate-level URL
    # (``...#profileId-{n}``) under this model. The frontend surfaces this
    # to mark imported plates in the instance picker. ``library-status`` uses
    # the same predicate for its bulk membership check.
    visibility = await resolve_row_visibility(db, current_user, api_key)
    existing_q = await db.execute(
        select(LibraryFile.id).where(
            _source_url_matches_model(model_id),
            LibraryFile.deleted_at.is_(None),
            *library_read_criteria(visibility),
        )
    )
    already_imported = [row[0] for row in existing_q.all()]

    return MakerWorldResolvedModel(
        model_id=model_id,
        profile_id=profile_id,
        design=design,
        instances=instances,
        already_imported_library_ids=already_imported,
    )


@router.post("/import", response_model=MakerWorldImportResponse)
async def import_instance(
    body: MakerWorldImportRequest,
    db: AsyncSession = DB_SESSION,
    current_user: User | None = RequirePermissionIfAuthEnabled(Permission.MAKERWORLD_IMPORT),
    api_key_cloud_owner: User | None = Depends(resolve_api_key_cloud_owner),
    api_key: APIKey | None = Depends(resolve_optional_api_key),
):
    """Download a specific MakerWorld instance (plate configuration) and save
    the 3MF into the library.

    De-duplicates by canonicalised source URL — if the same MakerWorld model
    was imported before (any plate), that existing LibraryFile is returned and
    no new download happens.
    """
    from backend.app.core.account_retirement import capture_account, require_current_account

    if body.folder_id is not None:
        folder_q = await db.execute(select(LibraryFolder).where(LibraryFolder.id == body.folder_id))
        target_folder = folder_q.scalar_one_or_none()
        if target_folder is None:
            raise HTTPException(status_code=404, detail="Folder not found")
        if target_folder.is_external and target_folder.external_readonly:
            raise HTTPException(
                status_code=403,
                detail="Cannot import into a read-only external folder",
            )
    cloud_token_user = current_user or api_key_cloud_owner
    visibility = await resolve_row_visibility(db, current_user, api_key)
    account = capture_account(visibility.user)
    dedupe_within = library_read_criteria(visibility)
    service = await _build_service(db, cloud_token_user)

    try:
        profile_id, manifest = await service.get_download_manifest(body.model_id, body.profile_id)
    except MakerWorldError as exc:
        await service.close()
        raise _map_service_error(exc) from exc

    # Keep the profile in the canonical URL so plates are deduplicated separately.
    source_url = _canonical_url(body.model_id, profile_id)
    signed_url = manifest["url"]
    # Basename-strip any path components from the upstream filename so a
    # malicious response (``name: "../../evil.3mf"``) can't persist a suspect
    # string into the library row or the UI. On-disk storage uses a UUID
    # filename regardless (see library.py), so this is defence-in-depth.
    raw_name = manifest.get("name")
    if isinstance(raw_name, str) and raw_name.strip():
        # MakerWorld emits percent-encoded names (`%20` for spaces, etc.)
        # because the same string round-trips through HTTP URLs in the
        # CDN download path. Decode before persisting so the library
        # row, the slice toast, and every later UI surface show the
        # human-readable form.
        suggested_name = os.path.basename(unquote(raw_name.strip())) or f"makerworld-{body.model_id}.3mf"
    else:
        suggested_name = f"makerworld-{body.model_id}.3mf"
    # Dedupe check upfront so we don't burn bandwidth re-downloading.
    if source_url:
        existing_q = await db.execute(
            LibraryFile.active().where(LibraryFile.source_url == source_url, *dedupe_within).limit(1)
        )
        existing_row = existing_q.scalar_one_or_none()
        if existing_row is not None:
            await service.close()
            response = MakerWorldImportResponse(
                library_file_id=existing_row.id,
                filename=existing_row.filename,
                folder_id=existing_row.folder_id,
                profile_id=profile_id,
                was_existing=True,
            )
            await require_current_account(db, account)
            return response

    try:
        file_bytes, download_filename = await service.download_3mf(signed_url)
    except MakerWorldError as exc:
        raise _map_service_error(exc) from exc
    finally:
        await service.close()

    # Prefer the server-provided human-readable filename; the signed URL's
    # path ends in a UUID that's not meaningful to users. Decode the
    # fallback path-tail too — same percent-encoding round-trip applies
    # there as on the manifest-supplied name.
    filename = suggested_name if suggested_name.endswith(".3mf") else unquote(download_filename)

    owner_id = await require_current_account(db, account)
    effective_folder_id = body.folder_id
    if effective_folder_id is None:
        # Default destination: a dedicated top-level "MakerWorld" folder. Keeps
        # imports out of the library root so power users can still organise
        # manually in subfolders, and auto-creates the folder on the first
        # import so users don't have to set it up themselves.
        mw_folder_q = await db.execute(
            select(LibraryFolder).where(
                LibraryFolder.name == "MakerWorld",
                LibraryFolder.parent_id.is_(None),
                LibraryFolder.is_external.is_(False),
            )
        )
        mw_folder = mw_folder_q.scalar_one_or_none()
        if mw_folder is None:
            mw_folder = LibraryFolder(name="MakerWorld", parent_id=None)
            db.add(mw_folder)
            await db.flush()
        effective_folder_id = mw_folder.id

    library_file, was_existing = await save_3mf_bytes_to_library(
        db,
        file_bytes=file_bytes,
        filename=filename,
        folder_id=effective_folder_id,
        source_type=_SOURCE_TYPE,
        source_url=source_url,
        owner_id=owner_id,
        dedupe_within=dedupe_within,
    )

    return MakerWorldImportResponse(
        library_file_id=library_file.id,
        filename=library_file.filename,
        folder_id=library_file.folder_id,
        profile_id=profile_id,
        was_existing=was_existing,
    )


@router.post(
    "/library-status",
    response_model=MakerWorldLibraryStatusResponse,
    summary="Local MakerWorld library membership (no cloud I/O)",
)
async def library_status(
    body: MakerWorldLibraryStatusRequest,
    db: AsyncSession = DB_SESSION,
    current_user: User | None = RequirePermissionIfAuthEnabled(Permission.MAKERWORLD_VIEW),
    api_key: APIKey | None = Depends(resolve_optional_api_key),
):
    """Report which of the given MakerWorld model IDs already have library files.

    DB-only: queries local ``LibraryFile`` provenance with the same canonical
    source-URL predicate ``/resolve`` uses for ``already_imported_library_ids``.
    Does **not** construct a model provider or call MakerWorld / Bambu cloud,
    so bulk collection/grid scans cannot trigger upstream rate limits.

    Response keys are decimal strings of each distinct requested ``model_id``;
    values are LibraryFile IDs the caller may read (empty list when none).
    Soft-deleted rows are excluded, and the caller's library ownership scope
    applies exactly as it does on resolve.
    """
    # Preserve request order while collapsing duplicates — JSON object keys
    # cannot repeat, and clients rarely care about duplicate lookups.
    unique_ids = list(dict.fromkeys(body.model_ids))
    if not unique_ids:
        return {}

    visibility = await resolve_row_visibility(db, current_user, api_key)
    # One OR of the per-model predicates — a 200-ID scan is one round-trip,
    # not 200. ``library_read_criteria`` collapses to ``false()`` when the
    # caller has neither library:read_own nor library:read_all, so the
    # response stays empty instead of leaking rows.
    membership = or_(*(_source_url_matches_model(model_id) for model_id in unique_ids))
    existing_q = await db.execute(
        select(LibraryFile.id, LibraryFile.source_url).where(
            membership,
            LibraryFile.deleted_at.is_(None),
            *library_read_criteria(visibility),
        )
    )
    return _library_status_map(unique_ids, [(row[0], row[1]) for row in existing_q.all()])


@router.get("/recent-imports", response_model=list[MakerWorldRecentImport])
async def recent_imports(
    limit: int = 10,
    db: AsyncSession = DB_SESSION,
    current_user: User | None = RequirePermissionIfAuthEnabled(Permission.MAKERWORLD_VIEW),
    api_key: APIKey | None = Depends(resolve_optional_api_key),
):
    """Last N MakerWorld imports, newest first.

    Surfaces files whose ``source_type`` is ``"makerworld"`` so the MakerWorld
    page can show a 'Recent imports' sidebar that persists across resolves.
    ``limit`` is clamped to ``[1, 50]`` to keep payloads sensible.
    """
    visibility = await resolve_row_visibility(db, current_user, api_key)
    capped = max(1, min(50, int(limit)))
    result = await db.execute(
        LibraryFile.active()
        .where(LibraryFile.source_type == _SOURCE_TYPE, *library_read_criteria(visibility))
        .order_by(LibraryFile.created_at.desc())
        .limit(capped)
    )
    rows = result.scalars().all()
    return [
        MakerWorldRecentImport(
            library_file_id=row.id,
            filename=row.filename,
            folder_id=row.folder_id,
            thumbnail_path=row.thumbnail_path,
            source_url=row.source_url,
            created_at=row.created_at.isoformat() if row.created_at else "",
        )
        for row in rows
    ]

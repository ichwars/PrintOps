"""Serve an authorized archive or print-run recording."""

from pathlib import Path
from typing import Literal

from fastapi import HTTPException
from fastapi.responses import FileResponse

from backend.app.models.archive import PrintArchive
from backend.app.models.print_log import PrintLogEntry
from backend.app.utils.safe_path import safe_join_under

TimelapseSource = Literal["primary", "layer"]


def archive_video_response(
    base_dir: Path, recording: PrintArchive | PrintLogEntry, source: TimelapseSource | None, print_name: str | None
) -> FileResponse:
    if source == "layer":
        path = recording.layer_timelapse_path
    elif source == "primary":
        path = recording.timelapse_path
    else:
        path = recording.timelapse_path or recording.layer_timelapse_path
    if not path:
        raise HTTPException(404, "Timelapse not found")

    timelapse_path = safe_join_under(base_dir, path)
    if not timelapse_path.exists():
        raise HTTPException(404, "Timelapse file not found")

    # Use file modification time as ETag to bust cache after processing
    mtime = int(timelapse_path.stat().st_mtime)

    # Detect media type from file extension (AVI from P1S before background conversion)
    suffix = timelapse_path.suffix.lower()
    media_type = {".mp4": "video/mp4", ".avi": "video/x-msvideo", ".mkv": "video/x-matroska"}.get(suffix, "video/mp4")
    ext = suffix if suffix in (".mp4", ".avi", ".mkv") else ".mp4"

    return FileResponse(
        path=timelapse_path,
        media_type=media_type,
        filename=f"{print_name or 'timelapse'}{ext}",
        headers={
            "Cache-Control": "no-cache, must-revalidate",
            "ETag": f'"{mtime}"',
        },
    )

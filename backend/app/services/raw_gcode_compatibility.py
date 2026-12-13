"""Check a raw G-code source against one explicitly configured printer profile."""

import hashlib
import json
from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from backend.app.utils.library_files import RawGcodeError

_ProfileText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
_Sha256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class RawGcodePrinterProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: _ProfileText
    printer_model: _ProfileText
    nozzle_mm: float = Field(gt=0, le=5, allow_inf_nan=False)


class StoredRawGcodePrinterProfile(RawGcodePrinterProfile):
    binding_id: UUID

    @property
    def sha256(self) -> str:
        canonical = json.dumps(self.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        return hashlib.sha256(canonical.encode()).hexdigest()


class RawGcodeQueueCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    printer_id: int = Field(gt=0)
    library_file_id: int | None = Field(default=None, gt=0)
    archive_id: int | None = Field(default=None, gt=0)
    source_sha256: _Sha256
    profile_sha256: _Sha256
    material: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
    plate_ready: bool = Field(strict=True)
    confirm_missing_metadata: bool = Field(default=False, strict=True)
    scheduled_time: datetime | None = None

    @model_validator(mode="after")
    def one_file(self):
        if (self.library_file_id is None) == (self.archive_id is None):
            raise ValueError("Select exactly one library file or archive.")
        return self


def missing_compatibility_fields(metadata: dict, profile: RawGcodePrinterProfile, material: str) -> list[str]:
    """Reject explicit conflicts and return only gaps a scoped user can attest."""
    if metadata["conflicting_fields"]:
        raise RawGcodeError("The G-code contains conflicting or invalid profile declarations.")
    if set(metadata["observed_tools"]) - {"T0", "extruder"}:
        raise RawGcodeError("The G-code selects a tool outside the supported single-tool profile.")
    expected = {
        "printer_model": profile.printer_model,
        "printer_profile": profile.name,
        "nozzle_diameters_mm": [profile.nozzle_mm],
        "filament_types": [material.strip().upper()],
    }
    declared = metadata["declared"]
    missing = []
    for field, required in expected.items():
        if field not in declared:
            missing.append(field)
            continue
        actual = declared[field]
        if field == "filament_types":
            actual = [value.strip().upper() for value in actual]
        if actual != required:
            raise RawGcodeError(f"Declared G-code metadata conflicts with the selected profile: {field}.")
    return missing

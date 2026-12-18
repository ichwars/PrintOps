"""Provider-independent state for the printer preview."""

from dataclasses import dataclass
from typing import Literal

PrinterActivity = Literal["idle", "printing", "paused", "complete", "cancelled", "error", "unknown", "not_ready"]


@dataclass(frozen=True)
class PrinterObservation:
    activity: PrinterActivity
    api_version: str | None = None
    provider_version: str | None = None
    filename: str | None = None
    progress: float | None = None
    nozzle_temperature: float | None = None
    bed_temperature: float | None = None
    history_available: bool = False

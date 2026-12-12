"""Public temperatures and timing of a queue preheat phase."""

from typing import Literal

from pydantic import BaseModel


class QueuePreheatStatus(BaseModel):
    stage: Literal["preheat", "soak"]
    bed_target: int
    chamber_target: int
    ends_at: str
    timed_out: bool = False

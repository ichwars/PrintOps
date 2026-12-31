"""Take over numbers that were issued elsewhere.

A business that moves to PrintOps has already handed out numbers in another
program. This reads such a number back through the sequence's own pattern and
moves the sequence past it, so the next number PrintOps issues cannot collide
with one that exists on paper.

Nothing here reissues a document: it only raises the counter. A number from a
closed period is refused rather than allowed to reopen it, and a number that
does not fit the pattern is refused instead of being guessed at.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.number_sequence import NumberSequence
from backend.app.services.number_sequence import _TOKEN_PATTERN
from backend.app.services.order_errors import ResourceNotFoundError, VersionConflictError

_COUNTER_WIDTH = re.compile(r"^\{(#+)\}$")
_MAX_CLAIM_ATTEMPTS = 10


class NumberClaimInvalid(ValueError):
    """The number cannot be read through this sequence, or belongs to a closed period."""


@dataclass(frozen=True, slots=True)
class ParsedNumber:
    """What a formatted number says: its counter and, when embedded, its period."""

    counter: int
    year: int | None
    month: int | None


def _pattern_regex(pattern: str, prefix: str) -> re.Pattern[str]:
    """Build the reader for one pattern, mirroring `format_number`."""
    parts: list[str] = []
    previous_end = 0
    counter_seen = False
    for match in _TOKEN_PATTERN.finditer(pattern):
        parts.append(re.escape(pattern[previous_end : match.start()]))
        token = match.group(0)
        if token == "{PREFIX}":
            parts.append(re.escape(prefix))
        elif token == "{YYYY}":
            parts.append(r"(?P<year>[0-9]{4})")
        elif token == "{YY}":
            parts.append(r"(?P<yy>[0-9]{2})")
        elif token == "{YYMM}":
            parts.append(r"(?P<yymm>[0-9]{4})")
        else:
            width = _COUNTER_WIDTH.fullmatch(token)
            if width is None or counter_seen:
                raise NumberClaimInvalid(f"The number pattern {pattern!r} cannot be read back")
            counter_seen = True
            # `format_number` pads to the token width but never truncates, so a
            # counter may be longer than the token.
            parts.append(rf"(?P<counter>[0-9]{{{len(width.group(1))},}})")
        previous_end = match.end()
    parts.append(re.escape(pattern[previous_end:]))
    return re.compile("".join(parts))


def parse_number(*, pattern: str, prefix: str, number: str) -> ParsedNumber | None:
    """Read a number back through the pattern, or `None` when it is not one of ours."""
    match = _pattern_regex(pattern, prefix).fullmatch(number)
    if match is None:
        return None
    groups = match.groupdict()
    year: int | None = None
    month: int | None = None
    if groups.get("year") is not None:
        year = int(groups["year"])
    if groups.get("yy") is not None:
        # A two-digit year cannot name a century, so the one PrintOps formats in
        # is assumed; a claim from before 2000 is not something a live sequence
        # can be sitting in.
        year = 2000 + int(groups["yy"])
    if groups.get("yymm") is not None:
        raw = groups["yymm"]
        year = 2000 + int(raw[:2])
        month = int(raw[2:])
        if not 1 <= month <= 12:
            return None
    return ParsedNumber(counter=int(groups["counter"]), year=year, month=month)


def _target_period(sequence: NumberSequence, parsed: ParsedNumber) -> str | None:
    """Return the period the number belongs to, or refuse when it cannot be named."""
    if sequence.reset_policy == "none":
        return None
    if sequence.reset_policy == "yearly":
        if parsed.year is None:
            raise NumberClaimInvalid(
                "This sequence resets yearly, so the number must carry the year ({YYYY}) to be taken over"
            )
        return f"{parsed.year:04d}"
    if parsed.year is None or parsed.month is None:
        raise NumberClaimInvalid(
            "This sequence resets monthly, so the number must carry year and month ({YYMM}) to be taken over"
        )
    return f"{parsed.year:04d}{parsed.month:02d}"


async def _load(session: AsyncSession, business_profile_id: int, sequence_id: int) -> NumberSequence:
    sequence = await session.scalar(
        select(NumberSequence).where(
            NumberSequence.id == sequence_id,
            NumberSequence.business_profile_id == business_profile_id,
        )
    )
    if sequence is None:
        raise ResourceNotFoundError(f"Number sequence {sequence_id} was not found")
    return sequence


def _next_state(
    sequence: NumberSequence,
    parsed: ParsedNumber,
) -> tuple[int, str | None]:
    """Return the counter and period the sequence must hold after the claim."""
    period = _target_period(sequence, parsed)
    if sequence.reset_policy == "none" or period is None:
        return max(sequence.next_value, parsed.counter + 1), sequence.current_period
    current = sequence.current_period
    if current is None or period > current:
        return parsed.counter + 1, period
    if period < current:
        raise NumberClaimInvalid(
            f"The number belongs to the closed period {period}; this sequence already counts in {current}"
        )
    return max(sequence.next_value, parsed.counter + 1), current


async def claim_number(
    session: AsyncSession,
    *,
    business_profile_id: int,
    sequence_id: int,
    number: str,
) -> NumberSequence:
    """Move a sequence past a number that was issued elsewhere.

    Claiming a number the sequence is already past changes nothing, so a
    takeover can be repeated without moving the counter twice.
    """
    sequence = await _load(session, business_profile_id, sequence_id)
    parsed = parse_number(pattern=sequence.pattern, prefix=sequence.prefix, number=number)
    if parsed is None:
        raise NumberClaimInvalid(
            f"The number {number!r} does not match the pattern {sequence.pattern!r} with prefix {sequence.prefix!r}"
        )
    next_value, current_period = _next_state(sequence, parsed)
    if next_value == sequence.next_value and current_period == sequence.current_period:
        return sequence

    for attempt in range(_MAX_CLAIM_ATTEMPTS):
        result = await session.execute(
            update(NumberSequence)
            .where(NumberSequence.id == sequence.id, NumberSequence.version == sequence.version)
            .values(
                next_value=next_value,
                current_period=current_period,
                version=NumberSequence.version + 1,
            )
            .returning(NumberSequence.id)
        )
        if result.scalar_one_or_none() is not None:
            claimed = await _load(session, business_profile_id, sequence_id)
            return claimed
        if attempt < _MAX_CLAIM_ATTEMPTS - 1:
            session.expire(sequence)
            sequence = await _load(session, business_profile_id, sequence_id)
            next_value, current_period = _next_state(sequence, parsed)

    raise VersionConflictError(f"Could not claim number {number!r} for sequence {sequence_id}")


__all__ = [
    "NumberClaimInvalid",
    "ParsedNumber",
    "claim_number",
    "parse_number",
]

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


def _pattern_regex(pattern: str, prefix: str) -> tuple[re.Pattern[str], list[tuple[str, int]]]:
    """Build the reader for one pattern, mirroring `format_number`.

    Every token gets its own numbered group: a pattern may legally repeat a
    date token (`{YYYY}-{YYYY}-{###}`), and two groups of the same name would
    not compile. The token list returned beside the expression says which group
    belongs to which token.
    """
    parts: list[str] = []
    tokens: list[tuple[str, int]] = []
    previous_end = 0
    counter_seen = False
    for match in _TOKEN_PATTERN.finditer(pattern):
        parts.append(re.escape(pattern[previous_end : match.start()]))
        token = match.group(0)
        index = len(tokens)
        tokens.append((token, index))
        if token == "{PREFIX}":
            parts.append(re.escape(prefix))
        elif token == "{YYYY}":
            parts.append(rf"(?P<t{index}>[0-9]{{4}})")
        elif token == "{YY}":
            parts.append(rf"(?P<t{index}>[0-9]{{2}})")
        elif token == "{YYMM}":
            parts.append(rf"(?P<t{index}>[0-9]{{4}})")
        else:
            width = _COUNTER_WIDTH.fullmatch(token)
            if width is None or counter_seen:
                raise NumberClaimInvalid(f"The number pattern {pattern!r} cannot be read back")
            counter_seen = True
            # `format_number` pads to the token width but never truncates, so a
            # counter may be longer than the token.
            parts.append(rf"(?P<t{index}>[0-9]{{{len(width.group(1))},}})")
        previous_end = match.end()
    parts.append(re.escape(pattern[previous_end:]))
    return re.compile("".join(parts)), tokens


def parse_number(*, pattern: str, prefix: str, number: str) -> ParsedNumber | None:
    """Read a number back through the pattern, or `None` when it is not one of ours.

    A year of zero is not a number PrintOps could have written — `format_number`
    never emits one, and `reserve_number` refuses period `0000` — so such a claim
    is refused here instead of leaving the sequence in a state it cannot count
    from.
    """
    regex, tokens = _pattern_regex(pattern, prefix)
    match = regex.fullmatch(number)
    if match is None:
        return None
    counter: int | None = None
    year: int | None = None
    month: int | None = None
    for token, index in tokens:
        # The prefix is matched but not captured: its group would only repeat
        # what the sequence already knows.
        if token == "{PREFIX}":
            continue
        raw = match.group(f"t{index}")
        if token == "{YY}":
            candidate = 2000 + int(raw)
        elif token == "{YYMM}":
            month = int(raw[2:])
            if not 1 <= month <= 12:
                return None
            candidate = 2000 + int(raw[:2])
        elif token == "{YYYY}":
            candidate = int(raw)
        else:
            counter = int(raw)
            continue
        if candidate < 1:
            return None
        if year is None:
            year = candidate
    if counter is None:
        return None
    return ParsedNumber(counter=counter, year=year, month=month)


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
    parsed = _read(sequence, number)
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
            # The prefix or pattern may have changed under us; the number has to
            # be read again through the configuration that is about to be used.
            parsed = _read(sequence, number)
            next_value, current_period = _next_state(sequence, parsed)

    raise VersionConflictError(f"Could not claim number {number!r} for sequence {sequence_id}")


def _read(sequence: NumberSequence, number: str) -> ParsedNumber:
    """Read the number through the sequence's current configuration."""
    parsed = parse_number(pattern=sequence.pattern, prefix=sequence.prefix, number=number)
    if parsed is None:
        raise NumberClaimInvalid(
            f"The number {number!r} does not match the pattern {sequence.pattern!r} with prefix {sequence.prefix!r}"
        )
    return parsed


__all__ = [
    "NumberClaimInvalid",
    "ParsedNumber",
    "claim_number",
    "parse_number",
]

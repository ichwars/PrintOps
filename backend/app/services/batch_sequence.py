"""Persist and enforce the order of jobs within an opt-in print batch."""

from sqlalchemy import func, or_, select
from sqlalchemy.orm import aliased

from backend.app.models.print_batch import PrintBatch
from backend.app.models.print_queue import PrintQueueItem

WAITING_PREFIX = "batch_predecessor:"
RESOLVABLE = ("failed", "cancelled", "skipped", "aborted")


def unfinished_ordered_steps():
    return (
        select(PrintQueueItem)
        .join(PrintBatch, PrintBatch.id == PrintQueueItem.batch_id)
        .where(
            PrintBatch.run_in_order.is_(True),
            PrintBatch.status != "cancelled",
            PrintQueueItem.batch_position.is_not(None),
            PrintQueueItem.status != "completed",
            PrintQueueItem.batch_step_skipped.is_(False),
        )
    )


def sequence_members(batch_ids):
    return (
        unfinished_ordered_steps()
        .where(PrintQueueItem.batch_id.in_(batch_ids))
        .order_by(PrintQueueItem.batch_position, PrintQueueItem.id)
    )


async def sequence_head(db, batch_id):
    return await db.scalar(sequence_members([batch_id]).limit(1))


async def sequence_heads(db, batch_ids):
    heads = {}
    if batch_ids:
        for item in await db.scalars(sequence_members(batch_ids)):
            heads.setdefault(item.batch_id, (item.id, item.batch_position))
    return heads


async def batch_dispatch_candidates(db, items):
    """Mark waiting batch members and return the jobs eligible for scheduling."""
    heads = await sequence_heads(db, {item.batch_id for item in items if item.batch_position is not None})
    candidates = []
    for item in items:
        head = heads.get(item.batch_id)
        if head is not None and head[0] != item.id:
            item.waiting_reason = f"{WAITING_PREFIX}{head[1]}"
            continue
        if item.waiting_reason and item.waiting_reason.startswith(WAITING_PREFIX):
            item.waiting_reason = None
        candidates.append(item)
    return candidates


async def next_batch_position(db, batch_id):
    return 1 + (
        await db.scalar(select(func.max(PrintQueueItem.batch_position)).where(PrintQueueItem.batch_id == batch_id)) or 0
    )


def batch_dispatch_allowed():
    earlier = aliased(PrintQueueItem)
    ordered_batch = (
        select(PrintBatch.id)
        .where(
            PrintBatch.id == PrintQueueItem.batch_id,
            PrintBatch.run_in_order.is_(True),
        )
        .exists()
    )
    active_batch = (
        select(PrintBatch.id).where(PrintBatch.id == PrintQueueItem.batch_id, PrintBatch.status != "cancelled").exists()
    )
    has_earlier_step = (
        select(earlier.id)
        .where(
            earlier.batch_id == PrintQueueItem.batch_id,
            earlier.batch_step_skipped.is_(False),
            earlier.status != "completed",
            or_(
                earlier.batch_position < PrintQueueItem.batch_position,
                (earlier.batch_position == PrintQueueItem.batch_position) & (earlier.id < PrintQueueItem.id),
            ),
        )
        .exists()
    )
    return ~ordered_batch | (
        active_batch
        & PrintQueueItem.batch_position.is_not(None)
        & PrintQueueItem.batch_step_skipped.is_(False)
        & ~has_earlier_step
    )

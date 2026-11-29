from collections import defaultdict
from datetime import date, timedelta, timezone

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.print_log import PrintLogEntry
from backend.app.models.printer import Printer
from backend.app.utils.local_time import calendar_bounds, day_zone, local_date_end, local_date_start, utcnow_naive


class FailureAnalysisService:
    """Service for analyzing print failure patterns.

    Reads from print_log_entries (per-event data) rather than print_archives
    so reprints contribute each run and orphan events (archive deleted, log
    row survived via ON DELETE SET NULL) still count consistently with
    Quick Stats. The archive-based predecessor diverged from Quick Stats
    after #1378 moved the rest of the page to per-event aggregation.
    """

    def __init__(self, db: AsyncSession):
        self.db = db

    async def analyze_failures(
        self,
        days: int | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
        printer_id: int | None = None,
        project_id: int | None = None,
        created_by_id: int | None = None,
        allowed_printer_ids: set[int] | None = None,
        include_unassigned: bool = True,
        tz: str | None = None,
        *,
        all_time: bool = False,
    ) -> dict:
        """Analyze failure patterns across logged print events."""
        base_filter = []
        dt_from, dt_to = calendar_bounds(date_from, date_to, tz)
        now = utcnow_naive()
        rolling_days = (30 if days is None else days) if not (date_from or date_to or all_time) else None
        if rolling_days is not None:
            dt_from = now - timedelta(days=rolling_days)
        if dt_from is not None:
            base_filter.append(PrintLogEntry.created_at >= dt_from)
        if dt_to is not None:
            base_filter.append(PrintLogEntry.created_at <= dt_to)
        if printer_id:
            base_filter.append(PrintLogEntry.printer_id == printer_id)
        if allowed_printer_ids is not None:
            assigned = PrintLogEntry.printer_id.in_(allowed_printer_ids)
            base_filter.append(or_(PrintLogEntry.printer_id.is_(None), assigned) if include_unassigned else assigned)
        # project_id is an archive-level concept; PrintLogEntry has no project
        # link, so we resolve it by archive_id where present.
        if project_id:
            from backend.app.models.archive import PrintArchive

            project_archive_ids = await self.db.execute(
                select(PrintArchive.id).where(PrintArchive.project_id == project_id)
            )
            archive_ids = [row[0] for row in project_archive_ids.fetchall()]
            if archive_ids:
                base_filter.append(PrintLogEntry.archive_id.in_(archive_ids))
            else:
                # No archives in this project → nothing to count
                base_filter.append(PrintLogEntry.id.is_(None))
        if created_by_id is not None:
            if created_by_id == -1:
                base_filter.append(PrintLogEntry.created_by_id.is_(None))
            else:
                base_filter.append(PrintLogEntry.created_by_id == created_by_id)
        range_end = dt_to or now
        range_start = dt_from
        if range_start is None:
            oldest, newest = (
                await self.db.execute(
                    select(func.min(PrintLogEntry.created_at), func.max(PrintLogEntry.created_at)).where(*base_filter)
                )
            ).one()
            range_end = dt_to or newest or now
            range_start = oldest or range_end

        zone = day_zone(tz)
        first_day = date_from or range_start.replace(tzinfo=timezone.utc).astimezone(zone).date()
        last_day = date_to or range_end.replace(tzinfo=timezone.utc).astimezone(zone).date()
        calendar_days = max(0, (last_day - first_day).days + 1)
        effective_days = rolling_days if rolling_days is not None else max(calendar_days, 1)

        failure_status = PrintLogEntry.status.in_(["failed", "aborted"])
        completed_status = PrintLogEntry.status == "completed"

        # Total counts
        total_result = await self.db.execute(select(func.count(PrintLogEntry.id)).where(*base_filter))
        total_prints = total_result.scalar() or 0

        successful_result = await self.db.execute(
            select(func.count(PrintLogEntry.id)).where(*base_filter, completed_status)
        )
        successful_prints = successful_result.scalar() or 0

        failed_result = await self.db.execute(select(func.count(PrintLogEntry.id)).where(*base_filter, failure_status))
        failed_prints = failed_result.scalar() or 0

        # Failure rate divides by quality-outcome prints only — a cancelled or
        # skipped print is neither a success nor a failure of the printer, so
        # including it in the denominator silently lowered the displayed rate
        # whenever the user stopped jobs (#1390). Total Prints (the absolute
        # count incl. cancelled) is still returned separately for the "X / Y
        # prints failed" caption.
        outcome_prints = successful_prints + failed_prints
        failure_rate = (failed_prints / outcome_prints * 100) if outcome_prints > 0 else 0

        # Failures by reason
        reason_result = await self.db.execute(
            select(
                PrintLogEntry.failure_reason,
                func.count(PrintLogEntry.id).label("count"),
            )
            .where(*base_filter, failure_status)
            .group_by(PrintLogEntry.failure_reason)
            .order_by(func.count(PrintLogEntry.id).desc())
        )
        failures_by_reason = {(row[0] or "Unknown"): row[1] for row in reason_result.fetchall()}

        # Failures by filament type
        filament_result = await self.db.execute(
            select(
                PrintLogEntry.filament_type,
                func.count(PrintLogEntry.id).label("count"),
            )
            .where(*base_filter, failure_status)
            .group_by(PrintLogEntry.filament_type)
            .order_by(func.count(PrintLogEntry.id).desc())
        )
        failures_by_filament = {(row[0] or "Unknown"): row[1] for row in filament_result.fetchall()}

        # Failures by printer
        printer_result = await self.db.execute(
            select(
                PrintLogEntry.printer_id,
                func.count(PrintLogEntry.id).label("count"),
            )
            .where(
                *base_filter,
                failure_status,
                PrintLogEntry.printer_id.isnot(None),
            )
            .group_by(PrintLogEntry.printer_id)
            .order_by(func.count(PrintLogEntry.id).desc())
        )
        failures_by_printer_id = {row[0]: row[1] for row in printer_result.fetchall()}

        # Get printer names
        if failures_by_printer_id:
            printers_result = await self.db.execute(
                select(Printer.id, Printer.name).where(Printer.id.in_(failures_by_printer_id.keys()))
            )
            printer_names = {row[0]: row[1] for row in printers_result.fetchall()}
            failures_by_printer = {
                printer_names.get(pid, f"Printer {pid}"): count for pid, count in failures_by_printer_id.items()
            }
        else:
            failures_by_printer = {}

        # Failures by hour of day
        failed_events_result = await self.db.execute(
            select(PrintLogEntry.started_at).where(
                *base_filter,
                failure_status,
                PrintLogEntry.started_at.isnot(None),
            )
        )
        failures_by_hour = defaultdict(int)
        for (started_at,) in failed_events_result.fetchall():
            if started_at:
                hour = started_at.hour
                failures_by_hour[hour] += 1
        failures_by_hour_complete = {h: failures_by_hour.get(h, 0) for h in range(24)}

        # Recent failures
        recent_result = await self.db.execute(
            select(PrintLogEntry)
            .where(*base_filter, failure_status)
            .order_by(PrintLogEntry.created_at.desc())
            .limit(10)
        )
        recent_failures = [
            {
                "id": e.archive_id,
                "print_name": e.print_name,
                "failure_reason": e.failure_reason,
                "filament_type": e.filament_type,
                "printer_id": e.printer_id,
                "created_at": e.created_at.isoformat() if e.created_at else None,
            }
            for e in recent_result.scalars().all()
        ]

        # Bound the weekly breakdown for long histories. The totals above still
        # include every run in the selected period.
        trend_data = []
        num_weeks = min((calendar_days + 6) // 7, 104)
        for index in range(num_weeks):
            last_week_day = last_day - timedelta(weeks=index)
            first_week_day = last_week_day - timedelta(days=min(6, (last_week_day - first_day).days))
            total, successful, failed = (
                await self.db.execute(
                    select(
                        func.count(PrintLogEntry.id),
                        func.count(PrintLogEntry.id).filter(completed_status),
                        func.count(PrintLogEntry.id).filter(failure_status),
                    ).where(
                        *base_filter,
                        PrintLogEntry.created_at >= local_date_start(first_week_day, zone),
                        PrintLogEntry.created_at <= min(local_date_end(last_week_day, zone), range_end),
                    )
                )
            ).one()
            week_outcome = successful + failed
            rate = (failed / week_outcome * 100) if week_outcome > 0 else 0

            trend_data.append(
                {
                    "week_start": first_week_day.isoformat(),
                    "total_prints": total,
                    "failed_prints": failed,
                    "failure_rate": round(rate, 1),
                }
            )

        trend_data.reverse()  # Oldest first

        return {
            "period_days": effective_days,
            "total_prints": total_prints,
            "failed_prints": failed_prints,
            "failure_rate": round(failure_rate, 1),
            "failures_by_reason": failures_by_reason,
            "failures_by_filament": failures_by_filament,
            "failures_by_printer": failures_by_printer,
            "failures_by_hour": failures_by_hour_complete,
            "recent_failures": recent_failures,
            "trend": trend_data,
        }

"""Start on a printer that reports no trays answers for no mapping (#4022).

Called on a printer that reports no status or no trays — switched off, or not
heard from since a restart — the Start button used to ask about a mapping it
could not judge, and a "Print Anyway" then kept a stored mapping nobody had
checked, which dispatch trusts. Such a job is now released as it is; dispatch
checks its mapping once the trays are known and holds it again if anything is
short or missing.
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import AsyncClient

from backend.app.services.filament_deficit import FilamentDeficit
from backend.app.services.print_scheduler import scheduler
from backend.tests.integration.test_print_queue_api import TestPrintQueueAPI as QueueApiFixtures

SCHED = "backend.app.services.print_scheduler"
ROUTE = "backend.app.api.routes.print_queue"
SHORT_ON_A1 = [
    FilamentDeficit(
        slot_id=1,
        ams_id=0,
        tray_id=0,
        filament_type="PLA",
        required_grams=505.0,
        remaining_grams=196.0,
    )
]


def _no_trays():
    return patch(f"{SCHED}.printer_manager.get_status", MagicMock(return_value=None))


def _trays():
    return (
        patch(f"{SCHED}.printer_manager.get_status", MagicMock(return_value=object())),
        patch.object(scheduler, "_build_loaded_filaments", MagicMock(return_value=[{"x": 1}])),
    )


class TestStartWithoutTrays:
    printer_factory = QueueApiFixtures.printer_factory
    archive_factory = QueueApiFixtures.archive_factory
    queue_item_factory = QueueApiFixtures.queue_item_factory

    @pytest.mark.parametrize("skip", [False, True], ids=["start", "print-anyway"])
    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_the_job_is_released_without_a_question_or_a_skip(
        self, async_client: AsyncClient, queue_item_factory, db_session, skip
    ):
        item = await queue_item_factory(manual_start=True)
        deficit = AsyncMock(return_value=SHORT_ON_A1)

        with _no_trays(), patch(f"{ROUTE}.compute_deficit_for_queue_item", deficit):
            query = "?skip_filament_check=true" if skip else ""
            response = await async_client.post(f"/api/v1/queue/{item.id}/start{query}")

        assert response.status_code == 200, response.text
        await db_session.refresh(item)
        assert (item.manual_start, item.filament_short, item.skip_filament_check) == (False, False, False)
        deficit.assert_not_awaited()

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_with_trays_the_deficit_is_asked_as_before(
        self, async_client: AsyncClient, queue_item_factory, db_session
    ):
        item = await queue_item_factory(manual_start=True)
        status, loaded = _trays()

        with status, loaded, patch(f"{ROUTE}.compute_deficit_for_queue_item", AsyncMock(return_value=SHORT_ON_A1)):
            response = await async_client.post(f"/api/v1/queue/{item.id}/start")

        assert response.status_code == 409
        assert response.json()["detail"]["code"] == "insufficient_filament"

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_print_anyway_is_kept_when_the_trays_are_known(
        self, async_client: AsyncClient, queue_item_factory, db_session
    ):
        item = await queue_item_factory(manual_start=True)
        status, loaded = _trays()

        with status, loaded:
            response = await async_client.post(f"/api/v1/queue/{item.id}/start?skip_filament_check=true")

        assert response.status_code == 200, response.text
        await db_session.refresh(item)
        assert item.skip_filament_check is True


class TestUnjudged:
    """The question Start asks itself before it asks anything else."""

    def _item(self, **fields):
        from backend.app.models.print_queue import PrintQueueItem

        defaults = {"skip_filament_check": False, "printer_id": 1}
        defaults.update(fields)
        return PrintQueueItem(**defaults)

    def test_nothing_to_judge_without_a_status(self):
        with _no_trays():
            assert scheduler.start_mapping_unjudged(self._item()) is True

    def test_nothing_to_judge_without_trays(self):
        status = patch(f"{SCHED}.printer_manager.get_status", MagicMock(return_value=object()))
        with status, patch.object(scheduler, "_build_loaded_filaments", MagicMock(return_value=[])):
            assert scheduler.start_mapping_unjudged(self._item()) is True

    def test_reported_trays_are_judged(self):
        status, loaded = _trays()
        with status, loaded:
            assert scheduler.start_mapping_unjudged(self._item()) is False

    def test_a_stored_print_anyway_keeps_its_mapping(self):
        with _no_trays():
            assert scheduler.start_mapping_unjudged(self._item(skip_filament_check=True)) is False

    def test_a_job_without_a_printer_is_judged_at_dispatch(self):
        with _no_trays():
            assert scheduler.start_mapping_unjudged(self._item(printer_id=None)) is False

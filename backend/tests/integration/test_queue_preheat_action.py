"""The queue start-now action only releases the active wait for the scoped job."""

import pytest

from backend.app.core.permissions import Permission
from backend.app.models.print_queue import PrintQueueItem
from backend.app.models.user import User
from backend.app.services.preheat_display import display_preheat
from backend.tests.integration.test_media_tokens import _admin_token, _make_user

pytestmark = pytest.mark.integration


async def test_start_now_releases_only_the_current_preheat(async_client, db_session, printer_factory):
    printer = await printer_factory()
    item = PrintQueueItem(printer_id=printer.id, status="pending", position=1)
    db_session.add(item)
    await db_session.commit()
    url = f"/api/v1/queue/{item.id}/start-now"
    assert (await async_client.post(url)).status_code == 409

    with display_preheat(printer.id, item.id, 60, 45, 600) as active:
        response = await async_client.post(url)
        assert response.status_code == 200
        assert response.json() == {"released": True}
        assert active.finish_requested.is_set()

    await db_session.refresh(item)
    assert item.status == "pending"


@pytest.mark.parametrize("owns_job", [True, False])
async def test_start_now_requires_job_ownership_and_actual_printer_scope(
    async_client, db_session, printer_factory, owns_job
):
    admin_jwt = await _admin_token(async_client, "queue-preheat")
    jwt, owner_id = await _make_user(
        async_client, admin_jwt, username="preheat-owner", permissions=[Permission.QUEUE_UPDATE_OWN.value]
    )
    printer = await printer_factory()
    owner = await db_session.get(User, owner_id)
    owner.allowed_printer_ids = [] if owns_job else [printer.id]
    item = PrintQueueItem(
        target_model="P2S", status="pending", position=1, created_by_id=owner_id if owns_job else None
    )
    db_session.add(item)
    await db_session.commit()

    with display_preheat(printer.id, item.id, 60, 45, 600) as active:
        response = await async_client.post(
            f"/api/v1/queue/{item.id}/start-now", headers={"Authorization": f"Bearer {jwt}"}
        )
        assert response.status_code == 403
        assert not active.finish_requested.is_set()

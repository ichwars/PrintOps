"""Integration tests for linking a print batch to a customer order (#632).

A batch may reference at most one customer order, and an order may have at
most one non-cancelled batch. Cancelling a batch releases the assignment
without deleting the row, so the order can be queued again.
"""

from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from backend.app.models.business_profile import BusinessProfile
from backend.app.models.calculation import Calculation, CalculationRevision, CalculationVariant
from backend.app.models.commerce import CustomerOrder, Offer
from backend.app.models.number_sequence import NumberSequence
from backend.app.models.print_batch import PrintBatch


@pytest.fixture
async def archive_factory(db_session):
    _counter = [0]

    async def _create_archive(**kwargs):
        from backend.app.models.archive import PrintArchive

        _counter[0] += 1
        counter = _counter[0]
        defaults = {
            "filename": f"batch_order_link_{counter}.3mf",
            "print_name": f"Batch Order Link {counter}",
            "file_path": f"/tmp/batch_order_link_{counter}.3mf",
            "file_size": 2048,
            "content_hash": f"batchlinkhash{counter:08d}",
            "status": "completed",
        }
        defaults.update(kwargs)
        archive = PrintArchive(**defaults)
        db_session.add(archive)
        await db_session.commit()
        await db_session.refresh(archive)
        return archive

    return _create_archive


async def _create_customer_order(db_session) -> CustomerOrder:
    """Create a minimal CustomerOrder with all required FKs satisfied."""
    profile = BusinessProfile(
        name="Batch Order Profile",
        legal_name="Batch Order GmbH",
        country_code="DE",
        default_currency="EUR",
        default_tax_rate=Decimal("19.00"),
    )
    db_session.add(profile)
    await db_session.flush()
    db_session.add_all(
        [
            NumberSequence(
                business_profile_id=profile.id,
                key="offer",
                prefix="ANG",
                pattern="{PREFIX}-{YYYY}-{#####}",
                reset_policy="yearly",
            ),
            NumberSequence(
                business_profile_id=profile.id,
                key="order",
                prefix="AUF",
                pattern="{PREFIX}-{YYYY}-{#####}",
                reset_policy="yearly",
            ),
        ]
    )
    calculation = Calculation(
        business_profile_id=profile.id,
        title="Batch order calc",
        status="approved",
    )
    calculation.variants.append(CalculationVariant(name="Standard", is_preferred=True, sort_order=0))
    db_session.add(calculation)
    await db_session.flush()
    revision = CalculationRevision(
        calculation_id=calculation.id,
        revision_number=1,
        snapshot={"calculation": {"id": calculation.id, "title": calculation.title}},
        production_cost=Decimal("10"),
        selling_price=Decimal("20"),
        currency="EUR",
    )
    db_session.add(revision)
    await db_session.flush()

    from backend.app.models.project import Project

    project = Project(name="Batch order project")
    db_session.add(project)
    await db_session.flush()

    offer = Offer(
        business_profile_id=profile.id,
        calculation_revision_id=revision.id,
        number="ANG-2026-00001",
        status="accepted",
        preferred_variant_sort_order=0,
        snapshot={"calculation": {"id": calculation.id}},
    )
    db_session.add(offer)
    await db_session.flush()

    order = CustomerOrder(
        business_profile_id=profile.id,
        offer_id=offer.id,
        project_id=project.id,
        number="AUF-2026-00001",
        status="active",
        accepted_snapshot={"calculation": {"id": calculation.id}},
    )
    db_session.add(order)
    await db_session.commit()
    await db_session.refresh(order)
    return order


async def _create_batch(async_client, archive_id: int, **extra):
    payload = {"name": "Test Batch", "archive_id": archive_id, "plates": [{"plate_id": 1, "quantity_target": 1}]}
    payload.update(extra)
    return await async_client.post("/api/v1/queue/batches", json=payload)


@pytest.mark.asyncio
@pytest.mark.integration
class TestBatchOrderLink:
    async def test_create_batch_with_order_id(self, async_client, db_session, archive_factory):
        order = await _create_customer_order(db_session)
        archive = await archive_factory()

        response = await _create_batch(async_client, archive.id, order_id=order.id)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["order_id"] == order.id
        assert body["order_number"] == order.number

    async def test_create_batch_without_order_id_unchanged(self, async_client, db_session, archive_factory):
        archive = await archive_factory()

        response = await _create_batch(async_client, archive.id)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["order_id"] is None
        assert body["order_number"] is None

    async def test_create_batch_with_nonexistent_order_returns_404(self, async_client, archive_factory):
        archive = await archive_factory()

        response = await _create_batch(async_client, archive.id, order_id=999999)
        assert response.status_code == 404, response.text
        assert "Order not found" in response.json()["detail"]

    async def test_second_batch_for_same_order_returns_409(self, async_client, db_session, archive_factory):
        order = await _create_customer_order(db_session)
        archive = await archive_factory()

        first = await _create_batch(async_client, archive.id, order_id=order.id, name="First")
        assert first.status_code == 200, first.text

        second = await _create_batch(async_client, archive.id, order_id=order.id, name="Second")
        assert second.status_code == 409, second.text
        detail = second.json()["detail"]
        assert "First" in detail
        assert str(first.json()["id"]) in detail

    async def test_completed_batch_still_blocks_new_batch(self, async_client, db_session, archive_factory):
        order = await _create_customer_order(db_session)
        archive = await archive_factory()

        first = await _create_batch(async_client, archive.id, order_id=order.id, name="Done")
        assert first.status_code == 200, first.text

        # Mark the first batch as completed directly in the DB.
        batch = await db_session.get(PrintBatch, first.json()["id"])
        batch.status = "completed"
        await db_session.commit()

        second = await _create_batch(async_client, archive.id, order_id=order.id, name="Again")
        assert second.status_code == 409, second.text
        assert "Done" in second.json()["detail"]

    async def test_cancelled_batch_releases_order_for_new_batch(self, async_client, db_session, archive_factory):
        order = await _create_customer_order(db_session)
        archive = await archive_factory()

        first = await _create_batch(async_client, archive.id, order_id=order.id, name="ToCancel")
        assert first.status_code == 200, first.text
        batch_id = first.json()["id"]

        # Cancel via the API (DELETE).
        cancelled = await async_client.delete(f"/api/v1/queue/batches/{batch_id}")
        assert cancelled.status_code == 200, cancelled.text

        # The cancelled batch still exists and still references the order.
        batch = await db_session.get(PrintBatch, batch_id)
        assert batch is not None
        assert batch.status == "cancelled"
        assert batch.order_id == order.id

        # A new batch for the same order is now accepted.
        second = await _create_batch(async_client, archive.id, order_id=order.id, name="AfterCancel")
        assert second.status_code == 200, second.text
        assert second.json()["order_id"] == order.id

    async def test_update_batch_set_order_id(self, async_client, db_session, archive_factory):
        order = await _create_customer_order(db_session)
        archive = await archive_factory()

        created = await _create_batch(async_client, archive.id)
        assert created.status_code == 200, created.text
        batch_id = created.json()["id"]
        assert created.json()["order_id"] is None

        updated = await async_client.patch(f"/api/v1/queue/batches/{batch_id}", json={"order_id": order.id})
        assert updated.status_code == 200, updated.text
        assert updated.json()["order_id"] == order.id
        assert updated.json()["order_number"] == order.number

    async def test_update_batch_clear_order_id(self, async_client, db_session, archive_factory):
        order = await _create_customer_order(db_session)
        archive = await archive_factory()

        created = await _create_batch(async_client, archive.id, order_id=order.id)
        assert created.status_code == 200, created.text
        batch_id = created.json()["id"]

        updated = await async_client.patch(f"/api/v1/queue/batches/{batch_id}", json={"order_id": None})
        assert updated.status_code == 200, updated.text
        assert updated.json()["order_id"] is None

    async def test_update_batch_to_conflicting_order_returns_409(self, async_client, db_session, archive_factory):
        order = await _create_customer_order(db_session)
        archive = await archive_factory()

        first = await _create_batch(async_client, archive.id, order_id=order.id, name="Holder")
        assert first.status_code == 200, first.text

        second = await _create_batch(async_client, archive.id, name="Wannabe")
        assert second.status_code == 200, second.text

        # Try to assign the second batch to the same order.
        conflict = await async_client.patch(f"/api/v1/queue/batches/{second.json()['id']}", json={"order_id": order.id})
        assert conflict.status_code == 409, conflict.text
        assert "Holder" in conflict.json()["detail"]

    async def test_update_batch_with_nonexistent_order_returns_404(self, async_client, archive_factory):
        archive = await archive_factory()
        created = await _create_batch(async_client, archive.id)
        assert created.status_code == 200, created.text

        response = await async_client.patch(f"/api/v1/queue/batches/{created.json()['id']}", json={"order_id": 999999})
        assert response.status_code == 404, response.text
        assert "Order not found" in response.json()["detail"]

    async def test_order_detail_includes_batches(self, async_client, db_session, archive_factory):
        order = await _create_customer_order(db_session)
        archive = await archive_factory()

        created = await _create_batch(async_client, archive.id, order_id=order.id, name="Linked")
        assert created.status_code == 200, created.text

        detail = await async_client.get(f"/api/v1/orders/{order.id}")
        assert detail.status_code == 200, detail.text
        body = detail.json()
        assert len(body["batches"]) == 1
        assert body["batches"][0]["id"] == created.json()["id"]
        assert body["batches"][0]["name"] == "Linked"

    async def test_order_detail_without_batches_returns_empty_list(self, async_client, db_session):
        order = await _create_customer_order(db_session)

        detail = await async_client.get(f"/api/v1/orders/{order.id}")
        assert detail.status_code == 200, detail.text
        assert detail.json()["batches"] == []

    async def test_batch_response_includes_order_number(self, async_client, db_session, archive_factory):
        order = await _create_customer_order(db_session)
        archive = await archive_factory()

        created = await _create_batch(async_client, archive.id, order_id=order.id)
        assert created.status_code == 200, created.text

        fetched = await async_client.get(f"/api/v1/queue/batches/{created.json()['id']}")
        assert fetched.status_code == 200, fetched.text
        assert fetched.json()["order_id"] == order.id
        assert fetched.json()["order_number"] == order.number

        listed = await async_client.get("/api/v1/queue/batches")
        assert listed.status_code == 200, listed.text
        match = next(b for b in listed.json() if b["id"] == created.json()["id"])
        assert match["order_id"] == order.id
        assert match["order_number"] == order.number

    async def test_database_index_refuses_second_active_batch(self, db_session, archive_factory):
        # The API pre-check is not enough under concurrency: the partial unique
        # index must also reject a second non-cancelled batch for the order.
        order = await _create_customer_order(db_session)
        archive = await archive_factory()

        db_session.add(PrintBatch(name="Holder", archive_id=archive.id, status="active", order_id=order.id))
        await db_session.commit()

        db_session.add(PrintBatch(name="Duplicate", archive_id=archive.id, status="active", order_id=order.id))
        with pytest.raises(IntegrityError):
            await db_session.commit()
        await db_session.rollback()

    async def test_database_index_allows_cancelled_then_active(self, db_session, archive_factory):
        order = await _create_customer_order(db_session)
        archive = await archive_factory()

        db_session.add(PrintBatch(name="Old", archive_id=archive.id, status="cancelled", order_id=order.id))
        db_session.add(PrintBatch(name="New", archive_id=archive.id, status="active", order_id=order.id))
        await db_session.commit()

        rows = (await db_session.execute(select(PrintBatch).where(PrintBatch.order_id == order.id))).scalars().all()
        assert sorted(batch.status for batch in rows) == ["active", "cancelled"]

    async def test_racing_create_still_returns_409_with_the_existing_batch(
        self, async_client, db_session, archive_factory, monkeypatch
    ):
        # The pre-check can miss a concurrent insert; the commit then hits the
        # unique index. That path must also answer 409 and name the batch.
        from backend.app.api.routes import print_queue_batches as routes

        order = await _create_customer_order(db_session)
        archive = await archive_factory()
        first = await _create_batch(async_client, archive.id, order_id=order.id, name="First")
        assert first.status_code == 200, first.text

        real = routes._find_conflicting_batch
        calls = {"count": 0}

        async def racing_find(db, order_id, *, exclude_batch_id=None):
            calls["count"] += 1
            if calls["count"] == 1:
                return None
            return await real(db, order_id, exclude_batch_id=exclude_batch_id)

        monkeypatch.setattr(routes, "_find_conflicting_batch", racing_find)

        second = await _create_batch(async_client, archive.id, order_id=order.id, name="Racing")
        assert second.status_code == 409, second.text
        assert "First" in second.json()["detail"]

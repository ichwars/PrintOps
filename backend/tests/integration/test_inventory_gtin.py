"""A spool carries the article's GTIN: from the form, from a scan, and in the CSV."""

from __future__ import annotations

import csv
import io

from httpx import AsyncClient
from sqlalchemy import select

from backend.app.models.spool import Spool

BASE = "/api/v1/inventory/spools"
EAN13 = "4006381333931"


async def test_a_spool_keeps_the_gtin_it_was_given(async_client: AsyncClient):
    created = await async_client.post(BASE, json={"material": "PLA", "gtin": "4006-3813 33931"})

    assert created.status_code == 200, created.text
    body = created.json()
    # Separators are dropped, so a typed barcode and a scanned one are one value.
    assert body["gtin"] == EAN13
    detail = await async_client.get(f"{BASE}/{body['id']}")
    assert detail.json()["gtin"] == EAN13


async def test_a_gtin_with_a_wrong_check_digit_is_refused(async_client: AsyncClient):
    response = await async_client.post(BASE, json={"material": "PLA", "gtin": "4006381333932"})

    assert response.status_code == 422


async def test_the_list_follows_a_scanned_barcode(async_client: AsyncClient):
    first = await async_client.post(BASE, json={"material": "PLA", "color_name": "Jade White", "gtin": EAN13})
    await async_client.post(BASE, json={"material": "PETG", "color_name": "Black", "gtin": "96385074"})

    listed = await async_client.get(BASE, params={"gtin": EAN13})
    spaced = await async_client.get(BASE, params={"gtin": "4006 3813 33931"})
    unknown = await async_client.get(BASE, params={"gtin": "036000291452"})
    broken = await async_client.get(BASE, params={"gtin": "nicht-eine-gtin"})

    assert first.status_code == 200, first.text
    assert [spool["id"] for spool in listed.json()] == [first.json()["id"]]
    assert [spool["id"] for spool in spaced.json()] == [first.json()["id"]]
    assert unknown.json() == []
    assert broken.json() == []


async def test_the_csv_export_writes_the_gtin_and_reads_it_back(async_client: AsyncClient, db_session):
    created = await async_client.post(BASE, json={"material": "PLA", "color_name": "Jade White", "gtin": EAN13})
    exported = await async_client.get(f"{BASE}/export")

    assert exported.status_code == 200, exported.text
    rows = list(csv.DictReader(io.StringIO(exported.content.decode("utf-8")), delimiter=","))
    assert rows[0]["gtin"] == EAN13

    # The exported file is what the importer accepts: into an empty inventory
    # the number survives instead of being dropped as an unknown column.
    await db_session.delete(await db_session.get(Spool, created.json()["id"]))
    await db_session.commit()
    imported = await async_client.post(
        f"{BASE}/import",
        files={"file": ("inventory.csv", exported.content, "text/csv")},
    )

    assert imported.status_code == 200, imported.text
    assert imported.json()["created"] == 1
    restored = (await db_session.scalars(select(Spool))).one()
    assert restored.gtin == EAN13

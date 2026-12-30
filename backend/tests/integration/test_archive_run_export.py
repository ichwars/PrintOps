"""Exports preserve each run, including open runs, and apply run filters."""

import csv
from datetime import datetime
from io import BytesIO

import pytest

from backend.app.models.user import User
from backend.app.services import failure_analysis
from backend.app.services.print_log import write_log_entry

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def test_exports_each_run_and_applies_inclusive_end_date(
    async_client, db_session, printer_factory, archive_factory
):
    printer = await printer_factory()
    archive = await archive_factory(printer.id, with_run=False)
    run_ids = {}
    for status, day, plate in (("aborted", 9, 1), ("failed", 10, 2), ("printing", 11, 3)):
        run = await write_log_entry(
            db_session,
            status=status,
            started_at=datetime(2026, 11, day, 22, 59),
            printer_id=printer.id,
            archive_id=archive.id,
            plate_id=plate,
        )
        run_ids[status] = str(run.id)
    await archive_factory(printer.id, with_run=False, status="archived", created_at=datetime(2026, 11, 8))
    await db_session.commit()

    export = "/api/v1/archives/export"
    fields = "run_id,plate_id,status"
    response = await async_client.get(export, params={"fields": fields})
    assert response.status_code == 200, response.text
    rows = list(csv.reader(response.text.splitlines()))
    assert rows == [
        ["Print ID", "Plate", "Status"],
        [run_ids["printing"], "3", "printing"],
        [run_ids["failed"], "2", "failed"],
        [run_ids["aborted"], "1", "aborted"],
        ["", "", "archived"],
    ]

    # The inclusive end day resolves in the selected zone, so pin UTC and keep
    # the test independent of the machine's time zone.
    filtered = await async_client.get(
        export,
        params={"fields": fields, "status": "failed,aborted", "date_to": "2026-11-10", "tz": "UTC"},
    )
    assert filtered.status_code == 200
    assert list(csv.reader(filtered.text.splitlines())) == [rows[0], *rows[2:4]]
    assert (await async_client.get(export, params={"fields": "id,extra_data"})).status_code == 400


async def test_csv_and_excel_export_write_user_text_as_text(async_client, printer_factory, archive_factory):
    from openpyxl import load_workbook

    printer = await printer_factory()
    await archive_factory(printer.id, print_name="=1+2")
    export = "/api/v1/archives/export"
    csv_response = await async_client.get(export, params={"fields": "print_name"})
    assert csv_response.text.splitlines()[1] == "'=1+2"
    xlsx_response = await async_client.get(export, params={"fields": "print_name", "format": "xlsx"})
    assert xlsx_response.status_code == 200
    book = load_workbook(BytesIO(xlsx_response.content), read_only=True)
    try:
        assert book.active["A2"].value == "=1+2"
        assert book.active["A2"].data_type == "s"
    finally:
        book.close()


@pytest.mark.parametrize("file_format", ["csv", "xlsx"])
async def test_export_names_colour_starter_and_order_of_each_run(
    async_client, db_session, printer_factory, archive_factory, file_format
):
    from openpyxl import load_workbook

    printer = await printer_factory()
    uploader = User(username="uploader")
    db_session.add(uploader)
    await db_session.commit()
    archive = await archive_factory(printer.id, with_run=False, filament_color="#00AE42", created_by_id=uploader.id)
    for day, color, username in ((10, None, None), (11, "#FF0000", "=starter")):
        run = await write_log_entry(
            db_session,
            status="completed",
            started_at=datetime(2026, 11, day),
            printer_id=printer.id,
            archive_id=archive.id,
            filament_color=color,
            created_by_username=username,
        )
        run.queue_label = "@order" if username else None
    for created_by_id, day in ((uploader.id, 9), (None, 8)):
        await archive_factory(
            printer.id,
            with_run=False,
            filament_color="#0000FF",
            created_by_id=created_by_id,
            created_at=datetime(2026, 11, day),
        )
    await db_session.commit()
    db_session.expunge_all()

    response = await async_client.get(
        "/api/v1/archives/export",
        params={"fields": "filament_color,created_by_username,queue_label", "format": file_format},
    )
    assert response.status_code == 200, response.text
    if file_format == "csv":
        rows = list(csv.reader(response.text.splitlines()))
        starter, order = "'=starter", "'@order"
    else:
        sheet = load_workbook(BytesIO(response.content)).active
        rows = [[value or "" for value in row] for row in sheet.values]
        starter, order = "=starter", "@order"
        assert sheet["B2"].data_type == sheet["C2"].data_type == "s"
    assert rows == [
        ["Filament Colour", "Started By", "Order Number"],
        ["#FF0000", starter, order],
        ["", "", ""],
        ["#0000FF", "uploader", ""],
        ["#0000FF", "", ""],
    ]

    default = await async_client.get("/api/v1/archives/export")
    assert {"Filament Colour", "Started By", "Order Number"} <= set(default.text.splitlines()[0].split(","))


async def test_statistics_spreadsheet_writes_text_values_as_data(db_session):
    from openpyxl import load_workbook

    from backend.app.services.export import ExportService

    service = ExportService(db_session)
    rows = [["Notes:", "Value"], ["=1+2", -12], ["@label", 'comma, "quote"']]
    csv_data = service._generate_csv_simple(rows)
    assert list(csv.reader(csv_data.decode().splitlines())) == [
        ["Notes:", "Value"],
        ["'=1+2", "-12"],
        ["'@label", 'comma, "quote"'],
    ]

    book = load_workbook(BytesIO(service._generate_xlsx_simple(rows)))
    try:
        sheet = book.active
        assert sheet["A1"].font.bold
        assert sheet["A2"].value == "=1+2" and sheet["A2"].data_type == "s"
        assert sheet["B2"].value == -12 and sheet["B2"].data_type == "n"
    finally:
        book.close()


@pytest.fixture
async def statistics_history(monkeypatch, db_session, printer_factory, archive_factory):
    monkeypatch.setattr(failure_analysis, "utcnow_naive", lambda: datetime(2027, 2, 1))
    printer = await printer_factory()
    user = User(username="statistics-user")
    db_session.add(user)
    await db_session.commit()
    for timestamp, status, created_by_id in (
        (datetime(2026, 10, 24, 21, 59, 59, 999999), "completed", None),
        (datetime(2026, 10, 24, 22), "aborted", None),
        (datetime(2026, 10, 25, 12), "failed", user.id),
        (datetime(2026, 10, 25, 22, 59, 59, 999999), "completed", None),
        (datetime(2026, 10, 25, 23), "completed", None),
        (datetime(2027, 1, 19), "completed", None),
    ):
        await archive_factory(printer.id, created_at=timestamp, status=status, created_by_id=created_by_id)


@pytest.mark.parametrize("file_format", ["csv", "xlsx"])
async def test_statistics_export_and_trend_use_the_selected_local_day(async_client, statistics_history, file_format):
    from openpyxl import load_workbook

    params = {
        "date_from": "2026-10-25",
        "date_to": "2026-10-25",
        "tz": "Europe/Berlin",
        "created_by_id": "-1",
    }
    dashboard = await async_client.get("/api/v1/archives/stats", params=params)
    analysis = await async_client.get("/api/v1/archives/analysis/failures", params=params)
    export = await async_client.get("/api/v1/archives/stats/export", params={**params, "format": file_format})
    for response in (dashboard, analysis, export):
        assert response.status_code == 200, response.text

    assert dashboard.json()["total_prints"] == 2
    assert dashboard.json()["failed_prints"] == 1
    if file_format == "csv":
        rows = list(csv.reader(export.text.splitlines()))
        assert rows[1:5] == [
            ["Period (days)", "1"],
            ["Total Prints", "2"],
            ["Failed Prints", "1"],
            ["Failure Rate (%)", "50.0"],
        ]
        assert rows[-1] == ["2026-10-25", "2", "1", "50.0"]
    else:
        book = load_workbook(BytesIO(export.content), read_only=True)
        try:
            rows = list(book.active.values)
            assert [row[:2] for row in rows[1:5]] == [
                ("Period (days)", 1),
                ("Total Prints", 2),
                ("Failed Prints", 1),
                ("Failure Rate (%)", 50),
            ]
            assert rows[-1] == ("2026-10-25", 2, 1, 50)
        finally:
            book.close()

    data = analysis.json()
    assert (data["period_days"], data["total_prints"], data["failed_prints"]) == (1, 2, 1)
    assert data["trend"] == [
        {"week_start": "2026-10-25", "total_prints": 2, "failed_prints": 1, "failure_rate": 50.0},
    ]


@pytest.mark.parametrize(
    ("params", "count"),
    [
        ({}, 1),
        ({"all_time": "true"}, 6),
        ({"date_to": "2026-10-25", "tz": "Europe/Berlin"}, 4),
        ({"date_from": "2026-10-25", "tz": "Europe/Berlin"}, 5),
    ],
)
async def test_statistics_export_and_analysis_apply_open_ended_periods(async_client, statistics_history, params, count):
    analysis = await async_client.get("/api/v1/archives/analysis/failures", params=params)
    export = await async_client.get("/api/v1/archives/stats/export", params=params)
    assert analysis.status_code == export.status_code == 200
    data = analysis.json()
    assert data["total_prints"] == count
    assert sum(week["total_prints"] for week in data["trend"]) == count
    assert ["Total Prints", str(count)] in list(csv.reader(export.text.splitlines()))

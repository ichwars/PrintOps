"""The file shape of the accounting export, without a database in the way."""

from __future__ import annotations

from decimal import Decimal

from backend.app.services.accounting_export import DOCUMENT_COLUMNS, _day, _money, render_csv


def test_amounts_read_back_as_numbers_in_a_german_spreadsheet():
    assert _money(Decimal("119")) == "119,00"
    assert _money(Decimal("119.5")) == "119,50"
    assert _money(Decimal("-0.4")) == "-0,40"
    assert _money(None) == "0,00"


def test_a_date_is_written_the_way_the_accounting_tools_expect_it():
    from datetime import date

    assert _day(date(2026, 7, 1)) == "01.07.2026"
    assert _day(None) == ""


def test_the_file_carries_a_bom_semicolons_and_crlf():
    content = render_csv(
        ("Belegnummer", "Gesamt"),
        [["RE-2026-0001", "119,00"], ["RE-2026-0002", "59,50"]],
    )

    assert content.startswith(b"\xef\xbb\xbf")
    assert content.endswith(b"\r\n")
    assert b"Belegnummer;Gesamt\r\n" in content
    assert content.count(b"\r\n") == 3
    assert content.decode("utf-8-sig") == ("Belegnummer;Gesamt\r\nRE-2026-0001;119,00\r\nRE-2026-0002;59,50\r\n")


def test_an_empty_period_still_names_its_columns():
    content = render_csv(DOCUMENT_COLUMNS, [])

    assert content.decode("utf-8-sig") == ";".join(DOCUMENT_COLUMNS) + "\r\n"

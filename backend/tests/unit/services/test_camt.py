"""Reading CAMT statements and proposing a match for a credit."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from backend.app.services.camt import (
    CamtError,
    _propose,
    parse_statement,
)

STATEMENT = """<?xml version="1.0" encoding="UTF-8"?>
<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.08">
  <BkToCstmrStmt>
    <Stmt>
      <Acct><Id><IBAN>DE02120300000000202051</IBAN></Id></Acct>
      <Ntry>
        <Amt Ccy="EUR">119.00</Amt>
        <CdtDbtInd>CRDT</CdtDbtInd>
        <BookgDt><Dt>2026-07-20</Dt></BookgDt>
        <ValDt><Dt>2026-07-21</Dt></ValDt>
        <NtryDtls>
          <TxDtls>
            <Refs><EndToEndId>RE-2026-0001</EndToEndId></Refs>
            <RmtInf><Ustrd>Rechnung RE-2026-0001 Atelier Nord</Ustrd></RmtInf>
            <RltdPties><Dbtr><Nm>Atelier Nord GmbH</Nm></Dbtr></RltdPties>
          </TxDtls>
        </NtryDtls>
      </Ntry>
      <Ntry>
        <Amt Ccy="EUR">40.00</Amt>
        <CdtDbtInd>DBIT</CdtDbtInd>
        <BookgDt><Dt>2026-07-22</Dt></BookgDt>
      </Ntry>
    </Stmt>
  </BkToCstmrStmt>
</Document>
"""


def _entry(**overrides) -> SimpleNamespace:
    fields = {
        "amount": Decimal("119.00"),
        "remittance": "Rechnung RE-2026-0001",
        "end_to_end_id": None,
        "booked_on": date(2026, 7, 20),
        "currency": "EUR",
        "counterparty": "Atelier Nord GmbH",
    }
    fields.update(overrides)
    return SimpleNamespace(**fields)


def _document(document_id: int, number: str, open_amount: str) -> SimpleNamespace:
    return SimpleNamespace(id=document_id, number=number, open_amount=Decimal(open_amount))


def test_a_statement_yields_its_booked_entries_with_signed_amounts():
    entries = parse_statement(STATEMENT.encode("utf-8"))

    assert len(entries) == 2
    credit = entries[0]
    assert credit.amount == Decimal("119.00")
    assert credit.currency == "EUR"
    assert credit.booked_on == date(2026, 7, 20)
    assert credit.valued_on == date(2026, 7, 21)
    assert credit.end_to_end_id == "RE-2026-0001"
    assert credit.remittance == "Rechnung RE-2026-0001 Atelier Nord"
    assert credit.counterparty == "Atelier Nord GmbH"
    assert credit.account_iban == "DE02120300000000202051"
    debit = entries[1]
    assert debit.amount == Decimal("-40.00")
    assert debit.valued_on is None


def test_the_same_entry_has_the_same_fingerprint():
    first, second = parse_statement(STATEMENT.encode("utf-8"))[:2]

    assert first.fingerprint == parse_statement(STATEMENT.encode("utf-8"))[0].fingerprint
    assert first.fingerprint != second.fingerprint


def test_a_statement_without_entries_is_refused():
    empty = STATEMENT.split("<Ntry>")[0] + "</Stmt></BkToCstmrStmt></Document>"

    with pytest.raises(CamtError):
        parse_statement(empty.encode("utf-8"))


def test_a_foreign_file_is_refused():
    with pytest.raises(CamtError):
        parse_statement(b"<html><body>not a statement</body></html>")


def test_an_empty_file_is_refused():
    with pytest.raises(CamtError):
        parse_statement(b"")


def test_a_document_number_in_the_remittance_wins_over_the_amount():
    documents = [
        _document(1, "RE-2026-0001", "119.00"),
        _document(2, "RE-2026-0002", "119.00"),
    ]

    document_id, reason = _propose(_entry(), documents)

    assert document_id == 1
    assert reason == "invoice_number_in_remittance"


def test_a_unique_open_amount_is_proposed_without_a_number():
    documents = [_document(1, "RE-2026-0001", "119.00"), _document(2, "RE-2026-0002", "50.00")]

    document_id, reason = _propose(_entry(remittance="Zahlung Dankeschön"), documents)

    assert document_id == 1
    assert reason == "unique_open_amount"


def test_two_candidates_with_the_same_amount_stay_unproposed():
    documents = [_document(1, "RE-2026-0001", "119.00"), _document(2, "RE-2026-0002", "119.00")]

    document_id, reason = _propose(_entry(remittance="Zahlung"), documents)

    assert document_id is None
    assert reason is None


def test_an_outgoing_entry_is_never_proposed():
    documents = [_document(1, "RE-2026-0001", "119.00")]

    document_id, reason = _propose(_entry(amount=Decimal("-119.00")), documents)

    assert document_id is None
    assert reason is None

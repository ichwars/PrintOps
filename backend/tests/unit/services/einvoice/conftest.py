from __future__ import annotations

import pytest

from backend.app.schemas.commercial_document import IssuedDocumentSnapshot
from backend.app.schemas.einvoice import CanonicalInvoice
from backend.tests.unit.services.einvoice.builders import build_canonical_invoice
from backend.tests.unit.services.einvoice.snapshots import build_snapshot


@pytest.fixture
def canonical_invoice() -> CanonicalInvoice:
    return build_canonical_invoice()


@pytest.fixture
def issued_snapshot(canonical_invoice: CanonicalInvoice) -> IssuedDocumentSnapshot:
    return build_snapshot(canonical_invoice)

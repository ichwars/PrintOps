from __future__ import annotations

from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator


class PrintServiceLine(BaseModel):
    """The production share of a print-service line.

    ``hourly_rate`` is the machine hour rate, ``material_share`` the material
    and energy that went into the run (the print run's actual cost minus its
    machine share), so the line shows both parts instead of one blended price.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    hourly_rate: Decimal = Field(ge=0)
    material_share: Decimal = Field(ge=0)
    printer_id: int | None = Field(default=None, gt=0)
    print_run_id: int | None = Field(default=None, gt=0)


LineKind = Literal["text", "warehouse_article", "print_service"]


def normalize_line_kind(value: str | None) -> LineKind:
    """Map a stored line kind onto the closed set the schema accepts."""

    if value == "warehouse_article":
        return "warehouse_article"
    if value == "print_service":
        return "print_service"
    return "text"


class CommercialDocumentLineDraft(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    position: int = Field(ge=1)
    description: str = Field(min_length=1, max_length=2000)
    quantity: Decimal
    unit_code: str = Field(min_length=1, max_length=16)
    unit_price: Decimal
    net_amount: Decimal
    tax_category_code: str = Field(min_length=1, max_length=8)
    tax_rate: Decimal = Field(ge=0, le=100)
    product_identifier: str | None = Field(default=None, max_length=255)
    line_kind: LineKind = "text"
    warehouse_article_id: int | None = Field(default=None, gt=0)
    source_data: dict[str, Any] = Field(default_factory=dict)
    internal_calculation: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def require_article_for_warehouse_line(self) -> CommercialDocumentLineDraft:
        """A warehouse line without an article would bill an unnamed shelf item."""

        if self.line_kind == "warehouse_article" and self.warehouse_article_id is None:
            raise ValueError("A warehouse line must reference a warehouse article")
        if self.line_kind != "warehouse_article" and self.warehouse_article_id is not None:
            raise ValueError("Only a warehouse line may reference a warehouse article")
        if self.line_kind == "print_service" and print_service_cost(self) is None:
            raise ValueError(
                "A print-service line needs internal_calculation.print_service with a hourly_rate and a material_share"
            )
        cost = print_service_cost(self)
        if cost is not None and self.quantity == 0 and cost.material_share != 0:
            # Zero units cannot carry the material: quantity × price would be
            # zero while the line bills the share, which no invoice reconciles.
            raise ValueError("A print-service line needs billable units for its material share")
        return self


def print_service_cost(line: CommercialDocumentLineDraft) -> PrintServiceLine | None:
    """Read the production share of a print-service line, or None when it is not one."""

    if line.line_kind != "print_service":
        return None
    payload = (line.internal_calculation or {}).get("print_service")
    if not isinstance(payload, dict):
        return None
    try:
        return PrintServiceLine(**payload)
    except ValidationError:
        return None


def print_service_net(line: CommercialDocumentLineDraft) -> Decimal | None:
    """What a print-service line must bill: hours × machine rate plus material.

    Rounded half up to cents, the same way every other money amount on a
    document is rounded, so the line total and the tax grouped over it agree.
    A cancellation arrives with a negative quantity, and a reversal has to take
    the material share with it — otherwise the reversed line would still carry
    the material it is meant to give back.
    """

    cost = print_service_cost(line)
    if cost is None:
        return None
    material = cost.material_share if line.quantity >= 0 else -cost.material_share
    return (line.quantity * cost.hourly_rate + material).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def print_service_unit_price(line: CommercialDocumentLineDraft) -> Decimal | None:
    """The price one unit has to carry so quantity × price equals the line total.

    An E-invoice line states one price, so the material share is spread over the
    units instead of sitting outside the arithmetic: two machine hours at 45.00
    plus 30.00 material bill as 2 × 60.00. Rates that do not divide evenly are
    carried to six decimals, the precision the line price column stores.
    """

    net = print_service_net(line)
    cost = print_service_cost(line)
    if net is None or cost is None:
        return None
    if line.quantity == 0:
        return cost.hourly_rate
    return (net / line.quantity).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)


class CommercialDocumentDraft(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    document_type: str = Field(min_length=1, max_length=32)
    business_profile_id: int = Field(gt=0)
    customer_id: int | None = Field(default=None, gt=0)
    external_issuer_number: str | None = Field(default=None, max_length=100)
    issue_date: date | None = None
    service_date: date | None = None
    due_date: date | None = None
    language: str = Field(min_length=2, max_length=16)
    currency: str = Field(min_length=3, max_length=3)
    lines: tuple[CommercialDocumentLineDraft, ...] = ()
    content_options: dict[str, Any] = Field(default_factory=dict)
    tax_decision: dict[str, Any] = Field(default_factory=dict)

    @field_validator("currency")
    @classmethod
    def normalize_draft_currency(cls, value: str) -> str:
        return value.upper()

    @model_validator(mode="after")
    def require_unique_line_positions(self) -> CommercialDocumentDraft:
        positions = [line.position for line in self.lines]
        if len(positions) != len(set(positions)):
            raise ValueError("Commercial document line positions must be unique")
        return self


class SnapshotLine(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    position: int = Field(ge=1)
    description: str = Field(min_length=1, max_length=2000)
    quantity: Decimal
    unit_code: str = Field(min_length=1, max_length=16)
    unit_price: Decimal
    net_amount: Decimal
    tax_category_code: str = Field(min_length=1, max_length=8)
    tax_rate: Decimal
    product_identifier: str | None = Field(default=None, max_length=255)
    metadata: dict[str, Any] = Field(default_factory=dict)


class IssuedDocumentSnapshot(BaseModel):
    """Immutable semantic payload frozen at the instant of issuance."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    document_type: str = Field(min_length=1, max_length=32)
    number: str = Field(min_length=1, max_length=100)
    issue_date: date
    service_date: date | None = None
    due_date: date | None = None
    language: str = Field(min_length=2, max_length=16)
    currency: str = Field(min_length=3, max_length=3)
    seller: dict[str, Any]
    buyer: dict[str, Any]
    # Reminder and dunning documents can be issued solely against a referenced
    # invoice and therefore legitimately contain no new commercial line.
    lines: tuple[SnapshotLine, ...] = ()
    totals: dict[str, Decimal]
    payment: dict[str, Any] = Field(default_factory=dict)
    references: tuple[dict[str, Any], ...] = ()
    text_blocks: tuple[dict[str, Any], ...] = ()
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, value: str) -> str:
        return value.upper()


class UpdateCommercialDocumentCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    expected_version: int = Field(ge=1)
    document: CommercialDocumentDraft


class VersionedDocumentCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    expected_version: int = Field(ge=1)


class IssueDocumentCommand(VersionedDocumentCommand):
    idempotency_key: str = Field(min_length=8, max_length=128)


class SuccessorDocumentCommand(VersionedDocumentCommand):
    successor_type: str = Field(min_length=1, max_length=32)
    relation_type: str = Field(default="successor", min_length=1, max_length=32)


class ReasonedDocumentCommand(VersionedDocumentCommand):
    reason: str = Field(min_length=1, max_length=2000)


class TaxOverrideDocumentCommand(ReasonedDocumentCommand):
    tax_decision: dict[str, Any]


class EInvoiceArtifactCommand(BaseModel):
    """Which E-invoice format to produce from the issued snapshot."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    standard: Literal["xrechnung", "zugferd"] = "xrechnung"
    syntax: Literal["ubl_2_1", "cii"] = "ubl_2_1"
    profile: Literal["xrechnung", "en16931"] = "xrechnung"


class RecordPaymentCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    amount: Decimal = Field(gt=0)
    paid_at: date
    # An early-payment discount settles part of the open amount without money
    # arriving, so it is declared next to the payment instead of reducing it.
    discount_amount: Decimal = Field(default=Decimal("0.00"), ge=0)
    method: Literal["bank_transfer", "cash", "card", "paypal", "other"] = "bank_transfer"
    reference: str | None = Field(default=None, max_length=255)
    note: str | None = Field(default=None, max_length=2000)


class CommercialDocumentLineRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    position: int
    description: str
    quantity: Decimal
    unit_code: str
    unit_price: Decimal
    net_amount: Decimal
    tax_category_code: str
    tax_rate: Decimal
    product_identifier: str | None
    line_kind: str = "text"
    warehouse_article_id: int | None = None
    print_service: PrintServiceLine | None = None


class CommercialDocumentArtifactRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: str
    content_type: str
    sha256: str
    validation_status: str
    rule_versions: dict[str, Any]
    original_role: Literal["original", "visual_copy", "component"] = "component"
    layout_configuration_id: int | None = None
    layout_version: int | None = None
    layout_effective_sha256: str | None = None
    renderer_version: str | None = None
    validator_version: str | None = None
    export_manifest: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class DocumentRelationRead(BaseModel):
    """One end of the document chain, as the document itself sees it.

    ``direction`` says which way the link points from the document that is
    being read: ``predecessor`` is the document this one came from (a quote
    behind an order confirmation), ``successor`` is one that came after it
    (an invoice behind a delivery note). ``relation_type`` keeps the reason the
    chain recorded, and ``number`` is the other document's number once it has
    one — a draft successor has none yet.
    """

    id: int
    direction: Literal["predecessor", "successor"]
    relation_type: str
    document_id: int
    document_type: str | None
    number: str | None
    relation_data: dict[str, Any] = Field(default_factory=dict)


class DocumentPaymentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    document_id: int
    amount: Decimal
    discount_amount: Decimal = Decimal("0.00")
    currency: str
    paid_at: date
    method: Literal["bank_transfer", "cash", "card", "paypal", "other"]
    reference: str | None
    note: str | None
    recorded_by_id: int | None
    created_at: datetime


class CommercialDocumentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    document_type: str
    business_profile_id: int
    customer_id: int | None
    customer_display_name: str | None = None
    source_offer_id: int | None
    source_order_id: int | None
    number: str | None
    external_issuer_number: str | None
    technical_status: str
    business_status: str
    payment_status: str
    dunning_level: int | None = None
    issue_date: date | None
    service_date: date | None
    due_date: date | None
    language: str
    currency: str
    subtotal_amount: Decimal
    tax_amount: Decimal
    total_amount: Decimal
    open_amount: Decimal
    content_options: dict[str, Any]
    tax_decision: dict[str, Any]
    lock_version: int
    created_at: datetime
    updated_at: datetime
    lines: list[CommercialDocumentLineRead]
    artifacts: list[CommercialDocumentArtifactRead]
    payments: list[DocumentPaymentRead] = Field(default_factory=list)
    # The chain this document sits in: what it was made from and what was made
    # from it. Empty lists mean it stands alone (a plain invoice, a quote).
    relations: list[DocumentRelationRead] = Field(default_factory=list)
    snapshot_sha256: str | None = None


class DocumentAuditEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    action: str
    object_type: str
    object_id: int
    actor_id: int | None
    reason: str | None
    before: dict[str, Any] | None
    after: dict[str, Any] | None
    correlation_id: str
    created_at: datetime


class OpenItemDiscountRead(BaseModel):
    """The early-payment discount that may still be granted on an open item."""

    model_config = ConfigDict(frozen=True)

    percent: Decimal
    days: int
    deadline: date
    amount: Decimal
    expired: bool


class OpenItemRead(BaseModel):
    """One unpaid or partially paid document, seen as an open item."""

    model_config = ConfigDict(frozen=True)

    document_id: int
    document_number: str | None
    document_type: str
    business_profile_id: int
    customer_id: int | None
    customer_name: str | None
    issue_date: date | None
    due_date: date | None
    currency: str
    total_amount: Decimal
    paid_amount: Decimal
    discount_total: Decimal
    open_amount: Decimal
    payment_status: str
    overdue_days: int
    discount: OpenItemDiscountRead | None = None


class CustomerOpenItemsRead(BaseModel):
    """The open items of one customer, summarised per currency."""

    model_config = ConfigDict(frozen=True)

    customer_id: int | None
    customer_name: str | None
    currency: str
    item_count: int
    overdue_count: int
    open_amount: Decimal
    overdue_amount: Decimal


class OpenItemsTotals(BaseModel):
    """Open-item totals of one currency; mixed currencies stay separate."""

    model_config = ConfigDict(frozen=True)

    currency: str
    item_count: int
    overdue_count: int
    open_amount: Decimal
    overdue_amount: Decimal


class OpenItemsResponse(BaseModel):
    """Open items together with the totals a customer file or clerk needs."""

    model_config = ConfigDict(frozen=True)

    as_of: date
    item_count: int
    totals: list[OpenItemsTotals] = Field(default_factory=list)
    items: list[OpenItemRead] = Field(default_factory=list)


class LiquidityBucketRead(BaseModel):
    """One week of the forecast: the money expected to arrive inside it."""

    model_config = ConfigDict(frozen=True)

    index: int
    start_date: date
    end_date: date
    item_count: int
    open_amount: Decimal
    overdue_amount: Decimal
    shifted_item_count: int = 0


class LiquidityPaymentShareRead(BaseModel):
    """What was already paid on the open items of one currency."""

    model_config = ConfigDict(frozen=True)

    paid_amount: Decimal
    discount_total: Decimal


class LiquidityCurrencyForecast(BaseModel):
    """The expected payment curve of one currency; currencies never mix.

    ``overdue_total`` is a fact about the contracts: everything past its due date.
    ``overdue_within_horizon`` is the part of it the buckets carry, and
    ``overdue_beyond_horizon`` the part a known late payer pushes out of the
    horizon — the two add up to ``overdue_total``.
    """

    model_config = ConfigDict(frozen=True)

    currency: str
    item_count: int
    open_total: Decimal
    overdue_total: Decimal
    overdue_item_count: int
    overdue_within_horizon: Decimal
    overdue_beyond_horizon: Decimal
    expected_within_horizon: Decimal
    expected_beyond_horizon: Decimal
    no_due_date_total: Decimal
    no_due_date_count: int
    payment_behaviour_applied: bool
    shifted_item_count: int
    payments: LiquidityPaymentShareRead | None = None
    buckets: list[LiquidityBucketRead] = Field(default_factory=list)


class LiquidityForecastResponse(BaseModel):
    """The cash that may still arrive from every currency's open items."""

    model_config = ConfigDict(frozen=True)

    as_of: date
    horizon_days: int
    bucket_days: int
    payments_included: bool
    item_count: int
    currencies: list[LiquidityCurrencyForecast] = Field(default_factory=list)


class DunningStageRead(BaseModel):
    """One configured dunning stage: its deadline, fee and interest rule."""

    model_config = ConfigDict(from_attributes=True)

    level: int
    wait_days: int
    fee: Decimal
    charge_interest: bool
    new_due_days: int
    escalation_hint: str | None = None


class DunningStatusRead(BaseModel):
    """Where a document stands in the dunning ladder, and what comes next."""

    model_config = ConfigDict(frozen=True)

    document_id: int
    payment_status: str
    open_amount: Decimal
    due_date: date | None
    overdue_days: int
    current_level: int
    next_level: int | None = None
    next_kind: str | None = None
    next_stage: DunningStageRead | None = None
    due_now: bool = False
    blocked_reason: str | None = None
    stages: list[DunningStageRead] = Field(default_factory=list)


class PrepareDunningNoticeCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    reason: str | None = Field(default=None, max_length=500)
    run_on: date | None = None


class DocumentDunningNoticeRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    document_id: int
    notice_document_id: int | None
    level: int
    kind: str
    wait_days: int
    fee: Decimal
    interest: Decimal
    new_due_date: date | None
    raised_on: date

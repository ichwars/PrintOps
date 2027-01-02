"""Payloads for the customer portal (#641).

Two groups live here on purpose: the shapes the portal itself answers with, and
the shapes the internal staff surface uses to hand out and cut off access. They
never share a permission model — the former is reached with a portal cookie, the
latter with an internal account.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


class PortalLoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=1, max_length=1024)
    persistent: bool = False


class PortalSessionRead(BaseModel):
    email: str
    display_name: str
    locale: str
    expires_at: datetime


class PortalDocumentRead(BaseModel):
    id: int
    number: str | None
    document_type: str
    issue_date: date | None
    due_date: date | None
    total_amount: Decimal
    paid_amount: Decimal
    open_amount: Decimal
    currency: str
    payment_status: str
    order_id: int | None
    order_number: str | None
    artifact_id: int | None


class PortalDocumentListResponse(BaseModel):
    items: list[PortalDocumentRead]
    truncated: bool = False


class PortalOrderRead(BaseModel):
    id: int
    number: str
    status: str
    created_on: date | None
    document_count: int
    open_amount: Decimal
    currency: str


class PortalPaymentRead(BaseModel):
    id: int
    paid_at: date
    document_id: int
    document_number: str | None
    amount: Decimal
    currency: str
    method: str
    reference: str | None


class PortalAddressRead(BaseModel):
    kind: str
    label: str | None
    street: str
    postal_code: str
    city: str
    country_code: str


class PortalMeRead(BaseModel):
    """What the customer may see and, in part, change."""

    display_name: str
    company_name: str | None
    first_name: str | None
    last_name: str | None
    vat_id: str | None
    email: str
    phone: str | None
    locale: str
    billing: PortalAddressRead | None
    delivery: PortalAddressRead | None


class PortalChangeRequest(BaseModel):
    """A change the customer asks for; staff confirm it before it applies."""

    model_config = ConfigDict(populate_by_name=True)

    kind: str = Field(pattern="^(billing|delivery|email)$")
    street: str | None = Field(default=None, max_length=255)
    postal_code: str | None = Field(default=None, max_length=32)
    city: str | None = Field(default=None, max_length=120)
    country_code: str | None = Field(default=None, min_length=2, max_length=2)
    email: str | None = Field(default=None, max_length=255)
    note: str | None = Field(default=None, max_length=1000)


class PortalPasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=1024)
    new_password: str = Field(min_length=12, max_length=1024)


class PortalForgotPassword(BaseModel):
    email: str = Field(min_length=3, max_length=255)


class PortalPhoneUpdate(BaseModel):
    """Phone is the one detail the customer changes without staff review."""

    phone: str | None = Field(default=None, max_length=64)


class PortalResetPassword(BaseModel):
    token: str = Field(min_length=10, max_length=128)
    new_password: str = Field(min_length=12, max_length=1024)


class PortalCloseAccess(BaseModel):
    password: str = Field(min_length=1, max_length=1024)


class PortalAccountCreate(BaseModel):
    customer_id: int
    email: str = Field(min_length=3, max_length=255)


class PortalAccountRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    customer_id: int
    email: str
    is_active: bool
    activated: bool
    invited_at: datetime | None
    last_login_at: datetime | None
    closed_at: datetime | None
    created_at: datetime


class PortalInviteResponse(BaseModel):
    """The link comes back only when no mail could be sent, so staff can hand it over."""

    mailed: bool
    link: str | None = None

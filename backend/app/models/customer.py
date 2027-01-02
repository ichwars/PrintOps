from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Table,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from backend.app.core.database import Base
from backend.app.core.text_normalization import (
    MAX_TAG_NAME_KEY_UTF8_BYTES,
    normalize_case_insensitive_key,
    normalize_tag_name_key,
)

if TYPE_CHECKING:
    from backend.app.models.document_configuration import CustomerDocumentPreference

# NFKC plus casefold can expand one code point to at most 18 code points in
# Python's current Unicode database, so persisted keys reserve that full width.
_NORMALIZED_KEY_EXPANSION = 18

customer_tag_links = Table(
    "customer_tag_links",
    Base.metadata,
    Column("customer_id", Integer, ForeignKey("customers.id", ondelete="CASCADE"), primary_key=True),
    Column("tag_id", Integer, ForeignKey("customer_tags.id", ondelete="CASCADE"), primary_key=True),
)


class Customer(Base):
    __tablename__ = "customers"
    __table_args__ = (
        CheckConstraint("kind IN ('company', 'person')", name="ck_customers_kind"),
        CheckConstraint(
            "status IN ('active', 'inactive', 'blocked')",
            name="ck_customers_status",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))
    display_name: Mapped[str] = mapped_column(String(255), index=True)
    display_name_key: Mapped[str] = mapped_column(
        String(255 * _NORMALIZED_KEY_EXPANSION),
    )
    company_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    first_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    last_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="active", index=True)
    preferred_locale: Mapped[str] = mapped_column(String(16), default="en")
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )

    accounts: Mapped[list[CustomerAccount]] = relationship(
        cascade="all, delete-orphan",
        lazy="selectin",
        order_by="CustomerAccount.id",
    )
    contacts: Mapped[list[CustomerContact]] = relationship(
        cascade="all, delete-orphan",
        lazy="selectin",
        order_by="CustomerContact.id",
    )
    addresses: Mapped[list[CustomerAddress]] = relationship(
        cascade="all, delete-orphan",
        lazy="selectin",
        order_by="CustomerAddress.id",
    )
    tax_identifiers: Mapped[list[CustomerTaxIdentifier]] = relationship(
        cascade="all, delete-orphan",
        lazy="selectin",
        order_by="CustomerTaxIdentifier.id",
    )
    tags: Mapped[list[CustomerTag]] = relationship(
        secondary=customer_tag_links,
        back_populates="customers",
        lazy="selectin",
        order_by="CustomerTag.name",
    )

    @validates("display_name")
    def populate_display_name_key(self, _key: str, value: str) -> str:
        self.display_name_key = normalize_case_insensitive_key(value)
        return value


class CustomerAccount(Base):
    __tablename__ = "customer_accounts"
    __table_args__ = (
        UniqueConstraint(
            "business_profile_id",
            "number_key",
            name="uq_customer_account_profile_number",
        ),
        UniqueConstraint(
            "customer_id",
            "business_profile_id",
            name="uq_customer_account_customer_profile",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id", ondelete="CASCADE"), index=True)
    business_profile_id: Mapped[int] = mapped_column(
        ForeignKey("business_profiles.id", ondelete="RESTRICT"),
        index=True,
    )
    number: Mapped[str] = mapped_column(String(50))
    number_key: Mapped[str] = mapped_column(
        String(50 * _NORMALIZED_KEY_EXPANSION),
    )
    preferred_currency: Mapped[str] = mapped_column(String(3))
    payment_term_days: Mapped[int] = mapped_column(Integer, default=14)
    delivery_terms: Mapped[str | None] = mapped_column(Text, nullable=True)
    discount_percent: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("0"))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    document_preference: Mapped[CustomerDocumentPreference | None] = relationship(
        "CustomerDocumentPreference",
        back_populates="account",
        cascade="all, delete-orphan",
        lazy="selectin",
        single_parent=True,
        uselist=False,
    )

    @validates("number")
    def populate_number_key(self, _key: str, value: str) -> str:
        self.number_key = normalize_case_insensitive_key(value)
        return value


class CustomerContact(Base):
    __tablename__ = "customer_contacts"

    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id", ondelete="CASCADE"), index=True)
    salutation: Mapped[str | None] = mapped_column(String(32), nullable=True)
    first_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    last_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    role: Mapped[str | None] = mapped_column(String(120), nullable=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    email_key: Mapped[str | None] = mapped_column(
        String(255 * _NORMALIZED_KEY_EXPANSION),
        nullable=True,
    )
    phone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False)
    include_on_documents: Mapped[bool] = mapped_column(Boolean, default=False)

    @validates("email")
    def populate_email_key(self, _key: str, value: str | None) -> str | None:
        self.email_key = normalize_case_insensitive_key(value) if value is not None else None
        return value


class CustomerAddress(Base):
    __tablename__ = "customer_addresses"

    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(16))
    label: Mapped[str | None] = mapped_column(String(100), nullable=True)
    additional: Mapped[str | None] = mapped_column(String(255), nullable=True)
    street: Mapped[str] = mapped_column(String(255))
    street_2: Mapped[str | None] = mapped_column(String(255), nullable=True)
    postal_code: Mapped[str] = mapped_column(String(32))
    city: Mapped[str] = mapped_column(String(120))
    region: Mapped[str | None] = mapped_column(String(120), nullable=True)
    country_code: Mapped[str] = mapped_column(String(2))
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)


class CustomerTaxIdentifier(Base):
    __tablename__ = "customer_tax_identifiers"
    __table_args__ = (
        UniqueConstraint(
            "customer_id",
            "kind",
            "value",
            name="uq_customer_tax_identifier",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(32))
    value: Mapped[str] = mapped_column(String(64))
    country_code: Mapped[str | None] = mapped_column(String(2), nullable=True)
    validation_status: Mapped[str] = mapped_column(String(16), default="unchecked")


class CustomerTag(Base):
    __tablename__ = "customer_tags"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    name_key: Mapped[str] = mapped_column(String(MAX_TAG_NAME_KEY_UTF8_BYTES))

    __table_args__ = (
        UniqueConstraint("name", name="uq_customer_tag_name"),
        UniqueConstraint("name_key", name="uq_customer_tag_name_key"),
    )

    customers: Mapped[list[Customer]] = relationship(
        secondary=customer_tag_links,
        back_populates="tags",
        lazy="selectin",
    )

    @validates("name")
    def populate_name_key(self, _key: str, value: str) -> str:
        self.name_key = normalize_tag_name_key(value)
        return value


class CustomerTask(Base):
    """A task or follow-up dated inside the customer file (#641)."""

    __tablename__ = "customer_tasks"
    __table_args__ = (
        CheckConstraint("kind IN ('task', 'follow_up')", name="ck_customer_tasks_kind"),
        CheckConstraint("status IN ('open', 'done', 'cancelled')", name="ck_customer_tasks_status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(16), default="task")
    title: Mapped[str] = mapped_column(String(255))
    details: Mapped[str | None] = mapped_column(Text, nullable=True)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(16), default="open", index=True)
    assigned_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )


class PortalAccount(Base):
    """Customer-portal login, deliberately not a ``User`` (#641).

    The portal is a second credential path: this row carries no role, no group
    and no permission, so an internal endpoint cannot authorise it by accident.
    ``password_hash`` stays empty until the customer redeems an invite link,
    and ``sessions_invalidated_at`` is what a password change or a block uses to
    cut every live session at once.
    """

    __tablename__ = "portal_accounts"

    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id", ondelete="CASCADE"), index=True)
    email: Mapped[str] = mapped_column(String(255))
    # Case-folded address; the login lookup and the uniqueness rule both use it.
    email_key: Mapped[str] = mapped_column(String(255), unique=True)
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    invited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    password_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sessions_invalidated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )

    @validates("email")
    def populate_email_key(self, _key: str, value: str) -> str:
        self.email_key = normalize_case_insensitive_key(value)
        return value

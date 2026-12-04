"""SQLAlchemy 2.0 ORM models for the enterprise CRM & contact-center domain."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def _utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    """Declarative base for all CRM tables."""


class Customer(Base):
    """Enterprise CRM customer record with loyalty tier and refund history metrics."""

    __tablename__ = "customers"

    customer_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(128), nullable=False)
    company_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    tier: Mapped[str] = mapped_column(
        String(32), nullable=False, index=True
    )  # standard | gold | enterprise
    lifetime_value_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    account_tenure_months: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    prior_refunds_90d: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    vip_flag: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    orders: Mapped[list[Order]] = relationship(
        back_populates="customer", cascade="all, delete-orphan"
    )
    tickets: Mapped[list[Ticket]] = relationship(
        back_populates="customer", cascade="all, delete-orphan"
    )


class Order(Base):
    """Customer order with delivery timestamp and billing metadata."""

    __tablename__ = "orders"

    order_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    customer_id: Mapped[str] = mapped_column(
        ForeignKey("customers.customer_id"), index=True, nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # processing | shipped | delivered | cancelled | refunded | partially_refunded
    total_amount_usd: Mapped[float] = mapped_column(Float, nullable=False)
    billed_amount_usd: Mapped[float] = mapped_column(Float, nullable=False)
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="USD")
    order_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    shipping_carrier: Mapped[str] = mapped_column(String(64), nullable=False, default="UPS")
    tracking_number: Mapped[str | None] = mapped_column(String(64), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    customer: Mapped[Customer] = relationship(back_populates="orders")
    line_items: Mapped[list[LineItem]] = relationship(
        back_populates="order", cascade="all, delete-orphan"
    )
    refunds: Mapped[list[Refund]] = relationship(
        back_populates="order", cascade="all, delete-orphan"
    )


class LineItem(Base):
    """Individual SKU line item within an order."""

    __tablename__ = "line_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[str] = mapped_column(
        ForeignKey("orders.order_id"), index=True, nullable=False
    )
    sku: Mapped[str] = mapped_column(String(64), nullable=False)
    product_name: Mapped[str] = mapped_column(String(255), nullable=False)
    category: Mapped[str] = mapped_column(
        String(64), nullable=False
    )  # hardware | software_license | accessory | final_sale | enterprise_seat | apparel
    quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    unit_price_usd: Mapped[float] = mapped_column(Float, nullable=False)
    is_final_sale: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    wrong_item_flag: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    order: Mapped[Order] = relationship(back_populates="line_items")


class Refund(Base):
    """Issued refund record protected by a database-enforced unique idempotency key."""

    __tablename__ = "refunds"

    refund_id: Mapped[str] = mapped_column(String(48), primary_key=True)
    order_id: Mapped[str] = mapped_column(
        ForeignKey("orders.order_id"), index=True, nullable=False
    )
    customer_id: Mapped[str] = mapped_column(
        ForeignKey("customers.customer_id"), index=True, nullable=False
    )
    amount_usd: Mapped[float] = mapped_column(Float, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="completed")
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    order: Mapped[Order] = relationship(back_populates="refunds")


class AccountCredit(Base):
    """Goodwill or billing-adjustment credit record with strict unique idempotency key."""

    __tablename__ = "credits"

    credit_id: Mapped[str] = mapped_column(String(48), primary_key=True)
    customer_id: Mapped[str] = mapped_column(
        ForeignKey("customers.customer_id"), index=True, nullable=False
    )
    order_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    amount_usd: Mapped[float] = mapped_column(Float, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="applied")
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class Ticket(Base):
    """Contact-center support ticket lifecycle record."""

    __tablename__ = "tickets"

    ticket_id: Mapped[str] = mapped_column(String(48), primary_key=True)
    customer_id: Mapped[str | None] = mapped_column(
        ForeignKey("customers.customer_id"), index=True, nullable=True
    )
    order_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    subject: Mapped[str] = mapped_column(String(255), nullable=False, default="Customer Support")
    channel: Mapped[str] = mapped_column(String(32), nullable=False, default="chat")
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="open"
    )  # open | in_progress | waiting_customer | resolved | escalated_tier2
    priority: Mapped[str] = mapped_column(
        String(16), nullable=False, default="medium"
    )  # low | medium | high | urgent
    assigned_queue: Mapped[str] = mapped_column(
        String(64), nullable=False, default="tier1_automated"
    )
    resolution_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    escalation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    customer: Mapped[Customer | None] = relationship(back_populates="tickets")


class IdempotencyKey(Base):
    """Persisted idempotency ledger mapping idempotency keys to canonical payload hashes and results."""

    __tablename__ = "idempotency_keys"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    tool_name: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    response_json: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="committed")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class RefundPolicy(Base):
    """Versioned tier-specific refund & escalation policy table."""

    __tablename__ = "refund_policies"

    policy_id: Mapped[str] = mapped_column(String(48), primary_key=True)
    version: Mapped[str] = mapped_column(String(16), nullable=False)
    tier: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    return_window_days: Mapped[int] = mapped_column(Integer, nullable=False)
    damaged_item_bonus_days: Mapped[int] = mapped_column(Integer, nullable=False, default=10)
    auto_refund_max_usd: Mapped[float] = mapped_column(Float, nullable=False)
    max_goodwill_credit_usd: Mapped[float] = mapped_column(Float, nullable=False)
    max_refunds_90d_auto: Mapped[int] = mapped_column(Integer, nullable=False)
    final_sale_refundable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    vip_auto_escalate_on_angry: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    effective_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    policy_summary: Mapped[str] = mapped_column(Text, nullable=False)

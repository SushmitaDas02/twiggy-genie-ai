from datetime import UTC, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import JSON

from app.database import Base


class CheckoutConfirmation(Base):
    __tablename__ = "checkout_confirmations"
    __table_args__ = (
        UniqueConstraint("confirmation_hash", name="uq_checkout_confirmation_hash"),
        UniqueConstraint("order_id", name="uq_checkout_confirmation_order"),
        CheckConstraint(
            "expires_at > created_at",
            name="ck_checkout_confirmation_expiry",
        ),
        CheckConstraint(
            "item_subtotal >= 0",
            name="ck_checkout_confirmation_item_subtotal",
        ),
        CheckConstraint(
            "delivery_fee >= 0",
            name="ck_checkout_confirmation_delivery_fee",
        ),
        CheckConstraint(
            "final_total >= 0",
            name="ck_checkout_confirmation_final_total",
        ),
        CheckConstraint(
            "final_total = item_subtotal + delivery_fee",
            name="ck_checkout_confirmation_total_composition",
        ),
        CheckConstraint(
            "consumed_at IS NULL OR order_id IS NOT NULL",
            name="ck_checkout_confirmation_consumed_order",
        ),
        CheckConstraint(
            "consumed_at IS NULL OR invalidated_at IS NULL",
            name="ck_checkout_confirmation_single_terminal_state",
        ),
        Index(
            "ix_checkout_confirmations_user_active",
            "user_id",
            "consumed_at",
            "invalidated_at",
        ),
        Index(
            "ix_checkout_confirmations_expires_at",
            "expires_at",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    confirmation_hash: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        index=True,
    )
    user_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    restaurant_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey("restaurants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    order_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("orders.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    cart_snapshot: Mapped[dict[str, object]] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"),
        nullable=False,
    )
    snapshot_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    delivery_address: Mapped[str] = mapped_column(String(500), nullable=False)
    item_subtotal: Mapped[int] = mapped_column(Integer, nullable=False)
    delivery_fee: Mapped[int] = mapped_column(Integer, nullable=False)
    final_total: Mapped[int] = mapped_column(Integer, nullable=False)
    requested_max_total: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )
    standard_confirmed: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
    )
    high_value_confirmed: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    consumed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    invalidated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    user: Mapped["User"] = relationship(back_populates="checkout_confirmations")
    restaurant: Mapped["Restaurant"] = relationship(
        back_populates="checkout_confirmations"
    )

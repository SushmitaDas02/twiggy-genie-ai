from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.agent.errors import ConfirmationEncryptionError
from app.config import get_settings
from app.models.conversation import PendingCheckout
from app.services.confirmation_service import hash_confirmation_id
from app.services.checkout_invalidation import invalidate_agent_pending_checkouts


@dataclass(frozen=True)
class PendingCheckoutClaim:
    claim_id: str
    claimed_at: datetime
    lease_expires_at: datetime
    recovered: bool


def sanitize_preview(preview: dict[str, Any]) -> dict[str, Any]:
    sanitized = {
        key: value
        for key, value in preview.items()
        if key not in {"confirmation_id", "confirmationId"}
    }
    return sanitized


class PendingCheckoutEncryption:
    def __init__(self, key: str) -> None:
        if not key:
            raise ConfirmationEncryptionError(
                "CHECKOUT_CONFIRMATION_ENCRYPTION_KEY is required"
            )
        try:
            self._fernet = Fernet(key.encode("utf-8"))
        except (TypeError, ValueError) as exc:
            raise ConfirmationEncryptionError(
                "Invalid CHECKOUT_CONFIRMATION_ENCRYPTION_KEY"
            ) from exc

    def encrypt(self, confirmation_id: str) -> str:
        return self._fernet.encrypt(confirmation_id.encode("utf-8")).decode("ascii")

    def decrypt(self, encrypted_confirmation_id: str) -> str:
        try:
            return self._fernet.decrypt(
                encrypted_confirmation_id.encode("ascii")
            ).decode("utf-8")
        except (InvalidToken, UnicodeDecodeError, UnicodeEncodeError) as exc:
            raise ConfirmationEncryptionError(
                "Could not decrypt pending confirmation"
            ) from exc


class PendingCheckoutStore:
    def __init__(
        self,
        encryption: PendingCheckoutEncryption,
        claim_lease_seconds: int | None = None,
    ) -> None:
        self._encryption = encryption
        self._claim_lease_seconds = (
            claim_lease_seconds
            if claim_lease_seconds is not None
            else get_settings().agent_claim_lease_seconds
        )
        if not 10 <= self._claim_lease_seconds <= 900:
            raise ValueError("Agent claim lease must be between 10 and 900 seconds")

    def create(
        self,
        db: Session,
        *,
        user_id: str,
        conversation_id: str,
        confirmation_id: str,
        preview: dict[str, Any],
        expires_at: datetime,
    ) -> PendingCheckout:
        existing = db.scalar(
            select(PendingCheckout).where(
                PendingCheckout.conversation_id == conversation_id,
                PendingCheckout.user_id == user_id,
            )
        )
        if existing is not None:
            result = db.execute(
                delete(PendingCheckout).where(
                    PendingCheckout.id == existing.id,
                    PendingCheckout.claim_state != "CLAIMED",
                )
            )
            if result.rowcount != 1:
                db.rollback()
                raise ConfirmationEncryptionError(
                    "A claimed checkout must be recovered before previewing again"
                )
            db.flush()

        pending = PendingCheckout(
            conversation_id=conversation_id,
            user_id=user_id,
            encrypted_confirmation_id=self._encryption.encrypt(
                confirmation_id
            ),
            confirmation_hash=hash_confirmation_id(confirmation_id),
            preview_json=sanitize_preview(preview),
            expires_at=expires_at,
            claim_state="ACTIVE",
        )
        db.add(pending)
        db.commit()
        db.refresh(pending)
        return pending

    def get_active(
        self,
        db: Session,
        *,
        user_id: str,
        conversation_id: str,
        current_address: str,
    ) -> PendingCheckout | None:
        pending = db.scalar(
            select(PendingCheckout).where(
                PendingCheckout.conversation_id == conversation_id,
                PendingCheckout.user_id == user_id,
            )
        )
        if pending is None:
            db.commit()
            return None
        now = datetime.now(UTC)
        expires_at = pending.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        preview_address = pending.preview_json.get("delivery_address")
        if (
            pending.consumed_at is not None
            or pending.invalidated_at is not None
            or pending.claim_state in {"COMPLETED", "INVALIDATED"}
            or expires_at <= now
            or preview_address != current_address
        ):
            self.invalidate(db, pending=pending)
            return None
        db.commit()
        return pending

    def matches_current_cart(
        self,
        *,
        pending: PendingCheckout,
        cart: dict[str, Any],
        current_address: str,
    ) -> bool:
        preview = pending.preview_json
        if preview.get("delivery_address") != current_address:
            return False
        if preview.get("restaurant_id") != cart.get("restaurant_id"):
            return False

        preview_items = sorted(
            preview.get("items", []),
            key=lambda item: item.get("dish_id", ""),
        )
        cart_items = sorted(
            cart.get("items", []),
            key=lambda item: item.get("dish_id", ""),
        )
        if len(preview_items) != len(cart_items):
            return False

        preview_groups = preview.get("restaurant_groups", [])
        cart_groups = cart.get("restaurant_groups", [])
        if (
            (len(preview_groups) > 1 or len(cart_groups) > 1)
            and any(
                not item.get("restaurant_id")
                for item in preview_items + cart_items
            )
        ):
            return False

        item_subtotal = 0
        for preview_item, cart_item in zip(preview_items, cart_items):
            preview_restaurant_id = preview_item.get(
                "restaurant_id",
                preview.get("restaurant_id"),
            )
            cart_restaurant_id = cart_item.get(
                "restaurant_id",
                cart.get("restaurant_id"),
            )
            preview_restaurant_name = preview_item.get(
                "restaurant_name",
                preview.get("restaurant_name"),
            )
            cart_restaurant_name = cart_item.get(
                "restaurant_name",
                cart.get("restaurant_name"),
            )
            if (
                preview_item.get("dish_id") != cart_item.get("dish_id")
                or preview_item.get("quantity") != cart_item.get("quantity")
                or preview_item.get("price") != cart_item.get("unit_price")
                or preview_item.get("subtotal") != cart_item.get("subtotal")
                or preview_restaurant_id != cart_restaurant_id
                or (
                    preview_restaurant_name is not None
                    and cart_restaurant_name is not None
                    and preview_restaurant_name != cart_restaurant_name
                )
                or cart_item.get("available") is not True
            ):
                return False
            item_subtotal += cart_item.get("subtotal", 0)

        return (
            preview.get("item_subtotal") == item_subtotal
            and preview.get("final_total") == cart.get("subtotal")
            and preview.get("delivery_fee") == 0
            and cart.get("subtotal") == item_subtotal
        )

    def decrypt(self, pending: PendingCheckout) -> str:
        confirmation_id = self._encryption.decrypt(
            pending.encrypted_confirmation_id
        )
        if hash_confirmation_id(confirmation_id) != pending.confirmation_hash:
            raise ConfirmationEncryptionError(
                "Pending confirmation hash mismatch"
            )
        return confirmation_id

    def invalidate(
        self,
        db: Session,
        *,
        pending: PendingCheckout,
    ) -> None:
        now = datetime.now(UTC)
        db.execute(
            update(PendingCheckout)
            .where(
                PendingCheckout.id == pending.id,
                PendingCheckout.consumed_at.is_(None),
                PendingCheckout.completed_at.is_(None),
                PendingCheckout.invalidated_at.is_(None),
            )
            .values(
                invalidated_at=now,
                claim_state="INVALIDATED",
            )
            .execution_options(synchronize_session=False)
        )
        db.commit()
        db.refresh(pending)

    def invalidate_for_conversation(
        self,
        db: Session,
        *,
        user_id: str,
        conversation_id: str,
    ) -> None:
        invalidate_agent_pending_checkouts(
            db,
            user_id=user_id,
            conversation_id=conversation_id,
        )
        db.commit()

    def claim_is_live(self, pending: PendingCheckout) -> bool:
        if pending.claim_state != "CLAIMED":
            return False
        lease_expires_at = pending.claim_lease_expires_at
        if lease_expires_at is None:
            return False
        if lease_expires_at.tzinfo is None:
            lease_expires_at = lease_expires_at.replace(tzinfo=UTC)
        return lease_expires_at > datetime.now(UTC)

    def claim_for_placement(
        self,
        db: Session,
        *,
        pending: PendingCheckout,
        user_id: str,
        conversation_id: str,
    ) -> PendingCheckoutClaim:
        claimed_at = datetime.now(UTC)
        recovered = pending.claim_state == "CLAIMED"
        lease_expires_at = claimed_at + timedelta(
            seconds=self._claim_lease_seconds
        )
        claim_id = str(uuid4())
        expires_at = pending.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        if expires_at <= claimed_at:
            self.invalidate(db, pending=pending)
            raise ConfirmationEncryptionError(
                "Pending checkout is no longer available"
            )
        result = db.execute(
            update(PendingCheckout)
            .where(
                PendingCheckout.id == pending.id,
                PendingCheckout.user_id == user_id,
                PendingCheckout.conversation_id == conversation_id,
                PendingCheckout.user_id == pending.user_id,
                PendingCheckout.conversation_id == pending.conversation_id,
                PendingCheckout.confirmation_hash == pending.confirmation_hash,
                PendingCheckout.consumed_at.is_(None),
                PendingCheckout.completed_at.is_(None),
                PendingCheckout.invalidated_at.is_(None),
                PendingCheckout.expires_at > claimed_at,
                (
                    (PendingCheckout.claim_state == "ACTIVE")
                    | (
                        (PendingCheckout.claim_state == "CLAIMED")
                        & (
                            PendingCheckout.claim_lease_expires_at
                            <= claimed_at
                        )
                    )
                ),
            )
            .values(
                claim_state="CLAIMED",
                claim_id=claim_id,
                claimed_at=claimed_at,
                claim_lease_expires_at=lease_expires_at,
            )
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:
            db.rollback()
            raise ConfirmationEncryptionError(
                "Pending checkout is no longer available"
            )
        db.commit()
        return PendingCheckoutClaim(
            claim_id=claim_id,
            claimed_at=claimed_at,
            lease_expires_at=lease_expires_at,
            recovered=recovered,
        )

    def complete_claim(
        self,
        db: Session,
        *,
        pending: PendingCheckout,
        claim_id: str,
        user_id: str,
        conversation_id: str,
        order_id: str,
    ) -> bool:
        completed_at = datetime.now(UTC)
        result = db.execute(
            update(PendingCheckout)
            .where(
                PendingCheckout.id == pending.id,
                PendingCheckout.user_id == user_id,
                PendingCheckout.conversation_id == conversation_id,
                PendingCheckout.user_id == pending.user_id,
                PendingCheckout.conversation_id == pending.conversation_id,
                PendingCheckout.confirmation_hash == pending.confirmation_hash,
                PendingCheckout.claim_state == "CLAIMED",
                PendingCheckout.claim_id == claim_id,
                PendingCheckout.consumed_at.is_(None),
                PendingCheckout.invalidated_at.is_(None),
                PendingCheckout.completed_at.is_(None),
            )
            .values(
                claim_state="COMPLETED",
                consumed_at=completed_at,
                completed_at=completed_at,
                order_id=order_id,
                claim_lease_expires_at=None,
            )
            .execution_options(synchronize_session=False)
        )
        db.commit()
        return result.rowcount == 1

    def release_claim(
        self,
        db: Session,
        *,
        pending: PendingCheckout,
        claim_id: str,
        invalidate: bool,
    ) -> None:
        now = datetime.now(UTC)
        values = {
            "claim_state": "INVALIDATED" if invalidate else "ACTIVE",
            "claim_id": None,
            "claimed_at": None,
            "claim_lease_expires_at": None,
            "invalidated_at": now if invalidate else None,
        }
        db.execute(
            update(PendingCheckout)
            .where(
                PendingCheckout.id == pending.id,
                PendingCheckout.claim_state == "CLAIMED",
                PendingCheckout.claim_id == claim_id,
                PendingCheckout.consumed_at.is_(None),
                PendingCheckout.invalidated_at.is_(None),
            )
            .values(**values)
            .execution_options(synchronize_session=False)
        )
        db.commit()

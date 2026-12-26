from datetime import UTC, datetime

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.models.conversation import PendingCheckout


def invalidate_agent_pending_checkouts(
    db: Session,
    *,
    user_id: str,
    conversation_id: str | None = None,
) -> None:
    conditions = [
        PendingCheckout.user_id == user_id,
        PendingCheckout.consumed_at.is_(None),
        PendingCheckout.invalidated_at.is_(None),
    ]
    if conversation_id is not None:
        conditions.append(
            PendingCheckout.conversation_id == conversation_id
        )
    db.execute(
        update(PendingCheckout)
        .where(*conditions)
        .values(
            invalidated_at=datetime.now(UTC),
            claim_state="INVALIDATED",
        )
        .execution_options(synchronize_session=False)
    )

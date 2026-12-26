import argparse
from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.conversation import redact_secrets
from app.database import SessionLocal
from app.models.conversation import ConversationMessage


def scrub_historical_messages(
    session_factory: Callable[[], Session] = SessionLocal,
    *,
    batch_size: int = 500,
) -> tuple[int, int]:
    if batch_size < 1:
        raise ValueError("batch_size must be greater than zero")

    last_id = 0
    processed = 0
    updated = 0

    while True:
        with session_factory() as db:
            try:
                messages = db.scalars(
                    select(ConversationMessage)
                    .where(ConversationMessage.id > last_id)
                    .order_by(ConversationMessage.id)
                    .limit(batch_size)
                ).all()
                if not messages:
                    db.rollback()
                    break

                for message in messages:
                    safe_content = redact_secrets(message.content)
                    if safe_content != message.content:
                        message.content = safe_content
                        updated += 1
                processed += len(messages)
                last_id = messages[-1].id
                db.commit()
            except Exception:
                db.rollback()
                raise

    return processed, updated


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Redact secrets from persisted conversation messages."
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=500,
        help="Maximum messages processed in each transaction (default: 500).",
    )
    args = parser.parse_args()
    processed, updated = scrub_historical_messages(
        SessionLocal,
        batch_size=args.batch_size,
    )
    print(f"Processed {processed} messages; redacted {updated}.")


if __name__ == "__main__":
    main()

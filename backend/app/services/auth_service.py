import secrets
from uuid import uuid4

from sqlalchemy.orm import Session

from app.core.security import create_access_token, hash_password
from app.models.user import User
from app.services.delivery_service import resolve_coordinates
from app.schemas.user import EvaluationTokenRequest, UserSignup


def create_user(
    db: Session,
    *,
    name: str,
    email: str,
    password: str,
    address: str,
    city: str,
    diet: str,
    allergens: list[str],
    budget: float,
    lat: float | None = None,
    lng: float | None = None,
) -> User:
    lat, lng = resolve_coordinates(city, lat, lng)
    user = User(
        id=str(uuid4()),
        name=name,
        email=email,
        password_hash=hash_password(password),
        address=address,
        city=city,
        lat=lat,
        lng=lng,
        diet=diet,
        allergens=allergens,
        default_budget=budget,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def register_user(db: Session, payload: UserSignup) -> User:
    return create_user(
        db,
        name=payload.name,
        email=str(payload.email),
        password=payload.password,
        address=payload.address,
        city=payload.city,
        diet=payload.diet.value,
        allergens=payload.allergens,
        budget=payload.budget,
        lat=payload.lat,
        lng=payload.lng,
    )


def create_evaluation_user(
    db: Session,
    payload: EvaluationTokenRequest,
) -> tuple[User, str]:
    identity = uuid4()
    user = create_user(
        db,
        name="Evaluation User",
        email=f"evaluation-{identity.hex}@eval.twiggy.invalid",
        password=secrets.token_urlsafe(48),
        address="Evaluation address",
        city=payload.city or "Bengaluru",
        diet=payload.diet.value,
        allergens=payload.allergens,
        budget=payload.budget or 2000,
        lat=payload.lat,
        lng=payload.lng,
    )
    return user, create_access_token(user.id)

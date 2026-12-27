from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.security import create_access_token, get_current_user, verify_password
from app.database import get_db
from app.models.user import User
from app.schemas.user import (
    AuthResponse,
    EvaluationTokenRequest,
    EvaluationTokenResponse,
    UserLogin,
    UserRead,
    UserSignup,
    UserUpdate,
)
from app.services.auth_service import create_evaluation_user, register_user
from app.models.confirmation import CheckoutConfirmation
from app.models.conversation import PendingCheckout
from app.services.delivery_service import resolve_coordinates


router = APIRouter(prefix="/api", tags=["authentication"])


def email_conflict() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail="An account with this email already exists",
    )


@router.post(
    "/auth/signup",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
)
def signup(payload: UserSignup, db: Session = Depends(get_db)) -> AuthResponse:
    if db.scalar(select(User.id).where(User.email == str(payload.email))):
        raise email_conflict()
    try:
        user = register_user(db, payload)
    except IntegrityError:
        db.rollback()
        raise email_conflict() from None
    return AuthResponse(access_token=create_access_token(user.id), user=user)


@router.post("/auth/login", response_model=AuthResponse)
def login(payload: UserLogin, db: Session = Depends(get_db)) -> AuthResponse:
    user = db.scalar(select(User).where(User.email == str(payload.email)))
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return AuthResponse(access_token=create_access_token(user.id), user=user)


@router.get("/auth/me", response_model=UserRead)
def read_profile(user: User = Depends(get_current_user)) -> User:
    return user


@router.put("/auth/me", response_model=UserRead)
def update_profile(
    payload: UserUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> User:
    fields = payload.model_dump(exclude_unset=True)
    if "budget" in fields:
        fields["default_budget"] = fields.pop("budget")
    if "diet" in fields and fields["diet"] is not None:
        fields["diet"] = fields["diet"].value
    if "email" in fields:
        if db.scalar(
            select(User.id).where(User.email == fields["email"], User.id != user.id)
        ):
            raise email_conflict()

    for field, value in fields.items():
        setattr(user, field, value)
    if "city" in fields and "lat" not in fields and "lng" not in fields:
        user.lat, user.lng = resolve_coordinates(user.city)
    if set(fields) & {
        "address",
        "city",
        "lat",
        "lng",
        "diet",
        "allergens",
        "default_budget",
    }:
        db.execute(
            update(CheckoutConfirmation)
            .where(
                CheckoutConfirmation.user_id == user.id,
                CheckoutConfirmation.consumed_at.is_(None),
            )
            .values(consumed_at=datetime.now(UTC))
        )
        db.query(PendingCheckout).filter(PendingCheckout.user_id == user.id).delete()
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise email_conflict() from None
    db.refresh(user)
    return user


@router.post(
    "/eval/token",
    response_model=EvaluationTokenResponse,
    status_code=status.HTTP_201_CREATED,
)
def evaluation_token(
    payload: EvaluationTokenRequest,
    db: Session = Depends(get_db),
) -> EvaluationTokenResponse:
    _, token = create_evaluation_user(db, payload)
    return EvaluationTokenResponse(token=token)

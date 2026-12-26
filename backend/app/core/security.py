from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pwdlib import PasswordHash
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.models.user import User


password_hasher = PasswordHash.recommended()
bearer_scheme = HTTPBearer(auto_error=False)
ACCESS_TOKEN_LIFETIME = timedelta(minutes=60)


def hash_password(password: str) -> str:
    return password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    return password_hasher.verify(password, password_hash)


def get_bearer_token(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> str:
    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired access token",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if credentials is None:
        raise unauthorized
    return credentials.credentials


def decode_access_token(token: str) -> dict[str, Any] | None:
    settings = get_settings()
    if len(settings.jwt_secret_key.encode("utf-8")) < 32:
        return None
    try:
        claims = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
            options={"require": ["sub", "exp", "iat", "type"]},
        )
    except jwt.InvalidTokenError:
        return None
    if claims.get("type") != "access":
        return None
    return claims


def resolve_user_from_claims(
    claims: dict[str, Any],
    db: Session,
) -> User | None:
    user = db.scalar(select(User).where(User.id == claims["sub"]))
    if user is None or not user.is_active:
        return None
    return user


def resolve_user_from_access_token(token: str, db: Session) -> User | None:
    claims = decode_access_token(token)
    if claims is None:
        return None
    return resolve_user_from_claims(claims, db)


def create_access_token(user_id: str, expires_delta: timedelta | None = None) -> str:
    settings = get_settings()
    if len(settings.jwt_secret_key.encode("utf-8")) < 32:
        raise RuntimeError(
            "JWT_SECRET_KEY must contain at least 32 bytes before issuing tokens"
        )

    now = datetime.now(UTC)
    expires_at = now + (expires_delta or ACCESS_TOKEN_LIFETIME)
    claims: dict[str, Any] = {
        "sub": user_id,
        "iat": now,
        "exp": expires_at,
        "type": "access",
    }
    return jwt.encode(claims, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired access token",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if credentials is None:
        raise unauthorized
    user = resolve_user_from_access_token(credentials.credentials, db)
    if user is None:
        raise unauthorized
    return user

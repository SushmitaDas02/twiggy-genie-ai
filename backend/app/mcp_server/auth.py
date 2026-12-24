from collections.abc import Callable

from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.fastmcp.exceptions import ToolError
from sqlalchemy.orm import Session

from app.core.security import decode_access_token, resolve_user_from_claims


def get_authenticated_user_id() -> str:
    user = auth_context_var.get()
    if not isinstance(user, AuthenticatedUser):
        raise ToolError("Authentication required")
    subject = user.access_token.subject
    if not subject:
        raise ToolError("Authentication context is missing a user")
    return subject


class JwtTokenVerifier(TokenVerifier):
    def __init__(self, session_factory: Callable[[], Session]) -> None:
        self._session_factory = session_factory

    async def verify_token(self, token: str) -> AccessToken | None:
        claims = decode_access_token(token)
        if claims is None:
            return None

        with self._session_factory() as db:
            user = resolve_user_from_claims(claims, db)
        if user is None:
            return None

        return AccessToken(
            token=token,
            client_id=user.id,
            scopes=["twiggy"],
            expires_at=int(claims["exp"]),
            subject=user.id,
            claims=claims,
        )

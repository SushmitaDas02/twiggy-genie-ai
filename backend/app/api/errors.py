from fastapi import HTTPException

from app.services.errors import CommerceError


def raise_commerce_error(exc: CommerceError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.detail)

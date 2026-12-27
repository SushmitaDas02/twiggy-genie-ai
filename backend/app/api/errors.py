from fastapi import HTTPException

from app.services.errors import CommerceError


def raise_commerce_error(exc: CommerceError) -> HTTPException:
    if exc.code is None:
        detail = exc.detail
    else:
        detail = {
            "code": exc.code,
            "message": exc.detail,
            **exc.metadata,
        }
    return HTTPException(status_code=exc.status_code, detail=detail)

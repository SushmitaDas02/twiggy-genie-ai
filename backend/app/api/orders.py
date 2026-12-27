from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.errors import raise_commerce_error
from app.core.security import get_current_user
from app.database import get_db
from app.models.user import User
from app.schemas.commerce import (
    CheckoutApprovalRequest,
    ConfirmationPreviewRead,
    OrderListResponse,
    OrderPreviewRequest,
    OrderRead,
    OrderStatusRead,
    PlaceOrderRequest,
)
from app.services.errors import CommerceError
from app.services.confirmation_service import (
    consume_checkout_confirmation,
    create_checkout_preview,
    record_checkout_approval,
)
from app.services.order_service import (
    cancel_order,
    get_order,
    list_orders,
    track_order,
)


router = APIRouter(prefix="/api/orders", tags=["orders"])


@router.post("/preview", response_model=ConfirmationPreviewRead)
def preview(
    payload: OrderPreviewRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ConfirmationPreviewRead:
    try:
        return create_checkout_preview(
            db,
            user=user,
            address=payload.address,
            requested_max_total=payload.max_total,
        )
    except CommerceError as exc:
        raise raise_commerce_error(exc) from None


@router.post("/confirm", response_model=ConfirmationPreviewRead)
def confirm_checkout(
    payload: CheckoutApprovalRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ConfirmationPreviewRead:
    try:
        return record_checkout_approval(
            db,
            user_id=user.id,
            confirmation_id=payload.confirmation_id,
            approval_type=payload.approval_type,
            confirmed=payload.confirmed,
        )
    except CommerceError as exc:
        raise raise_commerce_error(exc) from None


@router.post("", response_model=OrderRead, status_code=201)
def place(
    payload: PlaceOrderRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> OrderRead:
    try:
        if not payload.confirmation_id:
            raise CommerceError(
                409,
                "A valid checkout preview and explicit confirmation are required",
                code="CONFIRMATION_REQUIRED",
            )
        return consume_checkout_confirmation(
            db,
            user_id=user.id,
            confirmation_id=payload.confirmation_id,
            confirmed=payload.confirmed,
            address=payload.address,
        )
    except CommerceError as exc:
        raise raise_commerce_error(exc) from None


@router.get("", response_model=OrderListResponse)
def read_orders(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> OrderListResponse:
    return list_orders(db, user_id=user.id)


@router.get("/{order_id}", response_model=OrderRead)
def read_order(
    order_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> OrderRead:
    try:
        return get_order(db, user_id=user.id, order_id=order_id)
    except CommerceError as exc:
        raise raise_commerce_error(exc) from None


@router.get("/{order_id}/track", response_model=OrderStatusRead)
def read_tracking(
    order_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> OrderStatusRead:
    try:
        return track_order(db, user_id=user.id, order_id=order_id)
    except CommerceError as exc:
        raise raise_commerce_error(exc) from None


@router.post("/{order_id}/cancel", response_model=OrderRead)
def cancel(
    order_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> OrderRead:
    try:
        return cancel_order(db, user_id=user.id, order_id=order_id)
    except CommerceError as exc:
        raise raise_commerce_error(exc) from None

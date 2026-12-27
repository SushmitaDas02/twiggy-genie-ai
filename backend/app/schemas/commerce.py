from datetime import UTC, datetime
from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_serializer


def _utc_isoformat(value: datetime) -> str:
    # SQLite strips tzinfo here; application-generated values are stored in UTC.
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


class RestaurantRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    city: str
    cuisine: str
    description: str
    lat: float
    lng: float
    rating: float
    open_hours: str
    is_open: bool
    price_band: int


class RestaurantListResponse(BaseModel):
    items: list[RestaurantRead]
    total: int
    page: int
    page_size: int


class DishRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    restaurant_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    price: int
    prep_minutes: int
    rating: float
    description: str | None = None
    available: bool


class DishListResponse(BaseModel):
    items: list[DishRead]
    total: int
    page: int
    page_size: int


class CartItemAdd(BaseModel):
    dish_id: str = Field(min_length=1, max_length=16)
    quantity: int = Field(gt=0, le=100)
    max_total: int | None = Field(default=None, ge=0, le=1_000_000)


class CartItemUpdate(BaseModel):
    quantity: int = Field(gt=0, le=100)
    max_total: int | None = Field(default=None, ge=0, le=1_000_000)


class CartItemRead(BaseModel):
    dish_id: str
    restaurant_id: str
    restaurant_name: str
    name: str
    quantity: int
    unit_price: int
    subtotal: int
    available: bool
    dietary_allowed: bool = True
    dietary_issue: str | None = None
    over_profile_budget: bool = False
    over_requested_max_total: bool = False


class CartRestaurantGroup(BaseModel):
    restaurant_id: str
    restaurant_name: str
    items: list[CartItemRead]
    subtotal: int


class CartRead(BaseModel):
    restaurant_id: str | None
    restaurant_name: str | None
    items: list[CartItemRead]
    restaurant_groups: list[CartRestaurantGroup] = Field(default_factory=list)
    subtotal: int
    item_subtotal: int = 0
    fees: int = 0
    taxes: int = 0
    final_total: int = 0
    profile_budget: float = 0
    requested_max_total: int | None = None
    within_budget: bool = True
    within_requested_cap: bool = True
    budget_delta: float = 0


class ClearCartResponse(BaseModel):
    message: str = "Cart cleared"


class OrderPreviewRequest(BaseModel):
    address: str | None = Field(default=None, min_length=1, max_length=500)
    max_total: int | None = Field(default=None, ge=0, le=1_000_000)


class PlaceOrderRequest(BaseModel):
    address: str | None = Field(default=None, min_length=1, max_length=500)
    confirmation_id: str | None = Field(default=None, min_length=1, max_length=128)
    confirmed: bool = False


class CheckoutApprovalRequest(BaseModel):
    confirmation_id: str = Field(min_length=1, max_length=128)
    approval_type: Literal["standard", "high_value"]
    confirmed: bool


class OrderPreviewItem(BaseModel):
    dish_id: str
    restaurant_id: str
    restaurant_name: str
    name: str
    price: int
    quantity: int
    subtotal: int


class OrderPreviewRestaurantGroup(BaseModel):
    restaurant_id: str
    restaurant_name: str
    items: list[OrderPreviewItem]
    subtotal: int


class OrderPreviewRead(BaseModel):
    restaurant_id: str
    restaurant_name: str
    delivery_address: str
    items: list[OrderPreviewItem]
    restaurant_groups: list[OrderPreviewRestaurantGroup] = Field(default_factory=list)
    item_subtotal: int
    delivery_fee: int
    final_total: int
    fees: int = 0
    taxes: int = 0
    profile_budget: float = 0
    requested_max_total: int | None = None
    within_budget: bool = True
    within_requested_cap: bool = True
    budget_delta: float = 0


class ConfirmationPreviewRead(OrderPreviewRead):
    confirmation_id: str
    expires_at: datetime
    requires_high_value_approval: bool = False
    standard_confirmed: bool = False
    high_value_confirmed: bool = False


class SafeAlternativeRead(BaseModel):
    dish_id: str
    restaurant_id: str
    restaurant_name: str
    name: str
    veg_type: str
    jain_friendly: bool
    allergens: list[str]
    price: int
    in_profile_budget: bool
    within_requested_cap: bool


class DishRejectionRead(BaseModel):
    code: str
    message: str
    dish_id: str
    diet: str
    classification: str | None = None
    allergens: list[str] = Field(default_factory=list)
    alternatives: list[SafeAlternativeRead] = Field(default_factory=list)


class OrderStatus(str, Enum):
    PLACED = "PLACED"
    ACCEPTED = "ACCEPTED"
    PREPARING = "PREPARING"
    OUT_FOR_DELIVERY = "OUT_FOR_DELIVERY"
    DELIVERED = "DELIVERED"
    CANCELLED = "CANCELLED"


class OrderLifecycleStageRead(BaseModel):
    status: OrderStatus
    title: str
    description: str
    occurred_at: datetime | None
    is_completed: bool
    is_current: bool

    @field_serializer("occurred_at", when_used="json")
    def serialize_occurred_at(self, value: datetime | None) -> str | None:
        return _utc_isoformat(value) if value is not None else None


class OrderLifecycleRead(BaseModel):
    current_status_description: str
    stages: list[OrderLifecycleStageRead]
    completed_stages: list[OrderLifecycleStageRead]
    next_expected_stage: OrderStatus | None
    is_delivered: bool
    is_cancelled: bool


class OrderItemRead(BaseModel):
    dish_id: str | None
    restaurant_id: str
    restaurant_name: str
    name: str
    price: int
    quantity: int
    subtotal: int


class OrderRestaurantGroupRead(BaseModel):
    restaurant_id: str
    restaurant_name: str
    status: OrderStatus
    items: list[OrderItemRead]
    subtotal: int


class OrderRead(BaseModel):
    id: str
    user_id: str
    restaurant_id: str
    restaurant_name: str
    status: OrderStatus
    lifecycle: OrderLifecycleRead
    item_subtotal: int
    delivery_fee: int
    final_total: int
    delivery_address: str
    created_at: datetime
    updated_at: datetime
    items: list[OrderItemRead]
    restaurant_groups: list[OrderRestaurantGroupRead] = Field(default_factory=list)

    @field_serializer("created_at", "updated_at", when_used="json")
    def serialize_timestamps(self, value: datetime) -> str:
        return _utc_isoformat(value)


class OrderListResponse(BaseModel):
    items: list[OrderRead]
    total: int


class OrderStatusRead(BaseModel):
    order_id: str
    status: OrderStatus
    updated_at: datetime
    lifecycle: OrderLifecycleRead

    @field_serializer("updated_at", when_used="json")
    def serialize_updated_at(self, value: datetime) -> str:
        return _utc_isoformat(value)

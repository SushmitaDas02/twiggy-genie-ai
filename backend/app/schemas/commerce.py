from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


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
    eta_minutes: int | None = None
    accepting_orders: bool = False


class PaginatedRestaurants(BaseModel):
    items: list[RestaurantRead]
    page: int
    page_size: int
    total: int
    pages: int


class DishRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    restaurant_id: str
    name: str
    description: str | None = None
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    price: int
    prep_minutes: int
    rating: float
    is_available: bool
    eta_minutes: int | None = None


class PaginatedDishes(BaseModel):
    items: list[DishRead]
    page: int
    page_size: int
    total: int
    pages: int


class CartItemWrite(BaseModel):
    dish_id: str = Field(min_length=1)
    quantity: int = Field(gt=0)


class CartItemQuantity(BaseModel):
    quantity: int = Field(gt=0)


class CartItemRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    dish_id: str
    dish_name: str
    restaurant_id: str
    quantity: int
    unit_price: int
    subtotal: int


class CartRead(BaseModel):
    id: str
    restaurant_id: str | None
    items: list[CartItemRead]
    subtotal: int


class CheckoutRequest(BaseModel):
    delivery_address: str | None = Field(default=None, min_length=1, max_length=500)
    confirmation_id: str | None = Field(default=None, min_length=1, max_length=128)
    confirmed: bool = False


class HighValueAcknowledgmentRequest(BaseModel):
    confirmation_id: str = Field(min_length=1, max_length=128)
    acknowledged: bool


class CheckoutLine(BaseModel):
    dish_id: str
    dish_name: str
    quantity: int
    unit_price: int
    subtotal: int


class CheckoutPreview(BaseModel):
    confirmation_id: str | None = None
    restaurant_id: str
    restaurant_name: str
    delivery_address: str
    items: list[CheckoutLine]
    item_subtotal: int
    delivery_fee: int = 0
    final_total: int
    eta_minutes: int | None = None
    requires_high_value_confirmation: bool = False
    high_value_warning: str | None = None


class OrderItemRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    dish_id: str
    dish_name: str
    unit_price: float
    quantity: int
    subtotal: float


class OrderStatusHistoryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    status: str
    changed_at: datetime


class OrderRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    restaurant_id: str
    status: str
    item_subtotal: float
    delivery_fee: float
    final_total: float
    delivery_address: str
    created_at: datetime
    updated_at: datetime
    eta_minutes: int | None = None
    eta_remaining_minutes: int | None = None
    items: list[OrderItemRead]
    status_history: list[OrderStatusHistoryRead] = Field(default_factory=list)


class StatusTransition(BaseModel):
    status: Literal[
        "ACCEPTED",
        "PREPARING",
        "OUT_FOR_DELIVERY",
        "DELIVERED",
    ]

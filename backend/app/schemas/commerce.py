from datetime import datetime
from enum import Enum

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


class CartItemUpdate(BaseModel):
    quantity: int = Field(gt=0, le=100)


class CartItemRead(BaseModel):
    dish_id: str
    name: str
    quantity: int
    unit_price: int
    subtotal: int
    available: bool


class CartRead(BaseModel):
    restaurant_id: str | None
    restaurant_name: str | None
    items: list[CartItemRead]
    subtotal: int


class ClearCartResponse(BaseModel):
    message: str = "Cart cleared"


class OrderPreviewRequest(BaseModel):
    address: str | None = Field(default=None, min_length=1, max_length=500)


class PlaceOrderRequest(BaseModel):
    address: str | None = Field(default=None, min_length=1, max_length=500)


class OrderPreviewItem(BaseModel):
    dish_id: str
    name: str
    price: int
    quantity: int
    subtotal: int


class OrderPreviewRead(BaseModel):
    restaurant_id: str
    restaurant_name: str
    delivery_address: str
    items: list[OrderPreviewItem]
    item_subtotal: int
    delivery_fee: int
    final_total: int


class ConfirmationPreviewRead(OrderPreviewRead):
    confirmation_id: str
    expires_at: datetime


class OrderStatus(str, Enum):
    PLACED = "PLACED"
    ACCEPTED = "ACCEPTED"
    PREPARING = "PREPARING"
    OUT_FOR_DELIVERY = "OUT_FOR_DELIVERY"
    DELIVERED = "DELIVERED"
    CANCELLED = "CANCELLED"


class OrderItemRead(BaseModel):
    dish_id: str | None
    name: str
    price: int
    quantity: int
    subtotal: int


class OrderRead(BaseModel):
    id: str
    user_id: str
    restaurant_id: str
    restaurant_name: str
    status: OrderStatus
    item_subtotal: int
    delivery_fee: int
    final_total: int
    delivery_address: str
    created_at: datetime
    updated_at: datetime
    items: list[OrderItemRead]


class OrderListResponse(BaseModel):
    items: list[OrderRead]
    total: int


class OrderStatusRead(BaseModel):
    order_id: str
    status: OrderStatus
    updated_at: datetime

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class MCPOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MatchingDishOutput(MCPOutput):
    id: str
    name: str
    price: int
    veg_type: str
    jain_friendly: bool
    allergens: list[str]
    prep_minutes: int
    eta_minutes: int | None = None
    profile_compatible: bool


class RestaurantSearchItemOutput(MCPOutput):
    id: str
    name: str
    description: str
    city: str
    cuisine: str
    rating: float
    price_band: int
    is_open: bool
    accepting_orders: bool
    open_hours: str
    eta_minutes: int | None = None
    matching_dishes: list[MatchingDishOutput] = Field(default_factory=list)
    top_compatible_dishes: list[MatchingDishOutput] = Field(default_factory=list)


class FallbackDishOutput(MCPOutput):
    dish_id: str
    name: str
    price: int
    veg_type: str
    jain_friendly: bool
    allergens: list[str]
    eta_minutes: int | None = None
    profile_compatible: bool


class FallbackRestaurantSearchItemOutput(RestaurantSearchItemOutput):
    top_compatible_dishes: list[FallbackDishOutput] = Field(default_factory=list)


class RestaurantSearchOutput(MCPOutput):
    items: list[RestaurantSearchItemOutput]
    page: int
    page_size: int
    total: int
    pages: int
    available_cuisines_in_city: list[str] = Field(default_factory=list)
    fallback_restaurants: list[FallbackRestaurantSearchItemOutput] = Field(
        default_factory=list
    )


class MenuRestaurantOutput(MCPOutput):
    id: str
    name: str
    description: str
    is_open: bool
    accepting_orders: bool
    eta_minutes: int | None = None


class MenuDishOutput(MCPOutput):
    id: str
    name: str
    price: int
    is_available: bool
    veg_type: str
    jain_friendly: bool
    allergens: list[str]
    spice_level: int
    rating: float
    prep_minutes: int
    eta_minutes: int | None = None
    profile_compatible: bool
    profile_conflicts: list[dict[str, str]]


class MenuOutput(MCPOutput):
    restaurant: MenuRestaurantOutput
    items: list[MenuDishOutput]
    page: int
    page_size: int
    total: int
    pages: int


class CartLineOutput(MCPOutput):
    dish_id: str
    dish_name: str
    restaurant_id: str
    quantity: int
    unit_price: int
    subtotal: int


class CartOutput(MCPOutput):
    cart_id: str
    restaurant_id: str | None
    subtotal: int
    items: list[CartLineOutput]


class CheckoutLineOutput(MCPOutput):
    dish_id: str
    dish_name: str
    quantity: int
    unit_price: int
    subtotal: int


class CheckoutRestaurantOutput(MCPOutput):
    id: str
    name: str


class CheckoutPreviewOutput(MCPOutput):
    confirmation_id: str
    restaurant: CheckoutRestaurantOutput
    delivery_address: str
    items: list[CheckoutLineOutput]
    item_subtotal: int
    delivery_fee: int
    final_total: int
    eta_minutes: int | None = None
    requires_high_value_confirmation: bool
    high_value_warning: str | None


class AcknowledgmentOutput(MCPOutput):
    acknowledged: bool
    message: str


class OrderRestaurantOutput(MCPOutput):
    id: str
    name: str | None
    is_open: bool | None = None


class OrderItemOutput(MCPOutput):
    id: str
    dish_id: str
    dish_name: str
    quantity: int
    unit_price: float
    subtotal: float


class OrderStatusEventOutput(MCPOutput):
    id: str
    status: str
    changed_at: datetime


class OrderOutput(MCPOutput):
    id: str
    restaurant_id: str
    status: str
    restaurant: OrderRestaurantOutput
    delivery_address: str
    items: list[OrderItemOutput]
    item_subtotal: float
    delivery_fee: float
    final_total: float
    eta_minutes: int | None = None
    eta_remaining_minutes: int | None = None
    status_history: list[OrderStatusEventOutput] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class OrdersOutput(MCPOutput):
    orders: list[OrderOutput]
    total: int


class UsualOrdersOutput(MCPOutput):
    has_history: bool
    restaurant_id: str | None = None
    restaurant_name: str | None = None
    dish_id: str | None = None
    dish_name: str | None = None
    order_count: int = 0
    message: str

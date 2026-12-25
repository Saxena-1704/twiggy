"""Import all ORM models so Base.metadata is complete."""

from app.db.base import Base
from app.models.user import Address, Allergen, User, UserAllergen, UserProfile
from app.models.cart import Cart, CartItem
from app.models.catalog import Dish, DishAllergen, Restaurant, RestaurantHour
from app.models.order import Order, OrderConfirmation, OrderItem, OrderStatusHistory

__all__ = [
    "Base",
    "User",
    "UserProfile",
    "Address",
    "UserAllergen",
    "Allergen",
    "Restaurant",
    "RestaurantHour",
    "Dish",
    "DishAllergen",
    "Cart",
    "CartItem",
    "OrderConfirmation",
    "Order",
    "OrderItem",
    "OrderStatusHistory",
]

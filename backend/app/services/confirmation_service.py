"""Confirmation validity rules (expiry, one-time use, ownership, cart binding)."""

from __future__ import annotations

from datetime import datetime

from app.core.config import settings
from app.core.errors import DomainError
from app.models.order import OrderConfirmation
from app.services.pricing import build_cart_snapshot_hash

__all__ = ["build_cart_snapshot_hash", "assert_confirmation_usable"]


def assert_confirmation_usable(
    conf: OrderConfirmation, *, user_id, now: datetime
) -> None:
    """Enforce user binding, one-time use, invalidation, and expiry."""
    if conf.user_id != user_id:
        raise DomainError(
            status_code=403,
            code="confirmation_wrong_user",
            message="Confirmation does not belong to the authenticated user",
        )
    if conf.consumed_at is not None:
        raise DomainError(
            status_code=409,
            code="confirmation_already_used",
            message="Confirmation has already been consumed",
        )
    if conf.invalidated_at is not None:
        raise DomainError(
            status_code=409,
            code="confirmation_invalidated",
            message="Confirmation was invalidated by a cart or preview change",
        )
    expires_at = conf.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=settings.timezone)
    if expires_at <= now:
        raise DomainError(
            status_code=409,
            code="confirmation_expired",
            message="Confirmation has expired",
            details={"expires_at": expires_at.isoformat()},
        )

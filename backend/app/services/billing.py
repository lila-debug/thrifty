from __future__ import annotations

from datetime import UTC, datetime

import stripe
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.models import User

ACTIVE_SUBSCRIPTION_STATUSES = {"active", "trialing"}


class BillingNotConfigured(Exception):
    """Raised when Stripe secrets are missing for the current environment."""


class WebhookSignatureInvalid(Exception):
    """Raised when a Stripe webhook payload fails signature verification."""


class NoActiveSubscription(Exception):
    """Raised when a user has no Stripe subscription to cancel."""


def require_configured(settings: Settings) -> None:
    if not settings.stripe_secret_key or not settings.stripe_price_id_plus:
        raise BillingNotConfigured("Stripe is not configured for this environment.")


async def get_or_create_customer_id(session: AsyncSession, settings: Settings, user: User) -> str:
    if user.stripe_customer_id:
        return user.stripe_customer_id

    stripe.api_key = settings.stripe_secret_key
    customer = stripe.Customer.create(email=user.email, metadata={"user_id": user.id})
    user.stripe_customer_id = customer["id"]
    await session.commit()
    await session.refresh(user)
    return user.stripe_customer_id


def create_checkout_session_url(settings: Settings, customer_id: str, user_id: str) -> str:
    stripe.api_key = settings.stripe_secret_key
    checkout_session = stripe.checkout.Session.create(
        mode="subscription",
        customer=customer_id,
        client_reference_id=user_id,
        line_items=[{"price": settings.stripe_price_id_plus, "quantity": 1}],
        success_url=settings.stripe_checkout_success_url,
        cancel_url=settings.stripe_checkout_cancel_url,
    )
    return checkout_session["url"]


async def cancel_subscription(
    session: AsyncSession, settings: Settings, user: User
) -> stripe.Subscription:
    if not user.stripe_subscription_id:
        raise NoActiveSubscription("No active Stripe subscription for this user.")

    stripe.api_key = settings.stripe_secret_key
    subscription = stripe.Subscription.modify(
        user.stripe_subscription_id, cancel_at_period_end=True
    )
    user.stripe_subscription_status = subscription["status"]
    await session.commit()
    return subscription


def period_end_datetime(subscription: stripe.Subscription) -> datetime | None:
    period_end = subscription.get("current_period_end")
    if period_end is None:
        return None
    return datetime.fromtimestamp(period_end, UTC)


def construct_event(payload: bytes, signature: str, settings: Settings) -> stripe.Event:
    try:
        return stripe.Webhook.construct_event(payload, signature, settings.stripe_webhook_secret)
    except (stripe.error.SignatureVerificationError, ValueError) as exc:
        raise WebhookSignatureInvalid("Stripe webhook signature invalid.") from exc


async def find_user_by_customer_id(session: AsyncSession, customer_id: str) -> User | None:
    result = await session.execute(select(User).where(User.stripe_customer_id == customer_id))
    return result.scalar_one_or_none()


async def apply_checkout_completed(session: AsyncSession, event_object: dict) -> None:
    customer_id = event_object.get("customer")
    subscription_id = event_object.get("subscription")
    user_id = event_object.get("client_reference_id")

    user = None
    if customer_id:
        user = await find_user_by_customer_id(session, customer_id)
    if user is None and user_id:
        user = await session.get(User, user_id)
    if user is None:
        return

    user.stripe_customer_id = customer_id or user.stripe_customer_id
    user.stripe_subscription_id = subscription_id
    user.stripe_subscription_status = "active"
    user.tier = "plus"
    await session.commit()


async def apply_subscription_updated(session: AsyncSession, event_object: dict) -> None:
    customer_id = event_object.get("customer")
    if not customer_id:
        return
    user = await find_user_by_customer_id(session, customer_id)
    if user is None:
        return

    status = event_object.get("status", "")
    user.stripe_subscription_id = event_object.get("id", user.stripe_subscription_id)
    user.stripe_subscription_status = status
    user.tier = "plus" if status in ACTIVE_SUBSCRIPTION_STATUSES else "free"
    await session.commit()


async def apply_subscription_deleted(session: AsyncSession, event_object: dict) -> None:
    customer_id = event_object.get("customer")
    if not customer_id:
        return
    user = await find_user_by_customer_id(session, customer_id)
    if user is None:
        return

    user.stripe_subscription_status = "canceled"
    user.tier = "free"
    await session.commit()


async def handle_event(session: AsyncSession, event: stripe.Event) -> None:
    event_type = event["type"]
    event_object = event["data"]["object"]

    if event_type == "checkout.session.completed":
        await apply_checkout_completed(session, event_object)
    elif event_type == "customer.subscription.updated":
        await apply_subscription_updated(session, event_object)
    elif event_type == "customer.subscription.deleted":
        await apply_subscription_deleted(session, event_object)

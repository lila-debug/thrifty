from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Request, status
from sqlalchemy import select

from app.deps import CurrentUserDep, SessionDep, SettingsDep
from app.models import User
from app.schemas.billing import (
    BillingStatusResponse,
    CheckoutSessionResponse,
    PortalSessionResponse,
    WebhookAckResponse,
)
from app.services import stripe_billing

router = APIRouter(prefix="/v1/billing", tags=["billing"])

PLUS_ACTIVE_STATUSES = {"active", "trialing"}


def _require_configured(settings: SettingsDep) -> None:
    if not stripe_billing.is_configured(settings):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Billing is not configured on this server yet.",
        )


@router.post("/checkout-session", response_model=CheckoutSessionResponse)
async def create_checkout_session(
    user: CurrentUserDep,
    session: SessionDep,
    settings: SettingsDep,
) -> CheckoutSessionResponse:
    _require_configured(settings)
    try:
        if user.stripe_customer_id is None:
            user.stripe_customer_id = await stripe_billing.create_customer(
                settings, user.email, user.id
            )
            await session.commit()
        checkout = await stripe_billing.create_checkout_session(
            settings, user.stripe_customer_id, user.id
        )
    except stripe_billing.StripeError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    return CheckoutSessionResponse(url=checkout["url"])


@router.post("/portal-session", response_model=PortalSessionResponse)
async def create_portal_session(
    user: CurrentUserDep,
    settings: SettingsDep,
) -> PortalSessionResponse:
    _require_configured(settings)
    if user.stripe_customer_id is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="No billing account yet. Start a checkout first.",
        )
    try:
        portal = await stripe_billing.create_portal_session(settings, user.stripe_customer_id)
    except stripe_billing.StripeError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    return PortalSessionResponse(url=portal["url"])


@router.get("/status", response_model=BillingStatusResponse)
async def billing_status(
    user: CurrentUserDep,
    settings: SettingsDep,
) -> BillingStatusResponse:
    return BillingStatusResponse(
        tier=user.tier,
        plus_active=user.tier == "plus",
        current_period_end=user.plus_current_period_end,
        billing_configured=stripe_billing.is_configured(settings),
    )


async def _user_for_event(session: SessionDep, data: dict[str, Any]) -> User | None:
    reference = data.get("client_reference_id")
    if isinstance(reference, str) and reference:
        user = await session.get(User, reference)
        if user is not None:
            return user
    customer_id = data.get("customer")
    if isinstance(customer_id, str) and customer_id:
        result = await session.execute(select(User).where(User.stripe_customer_id == customer_id))
        return result.scalar_one_or_none()
    return None


def _period_end(data: dict[str, Any]) -> datetime | None:
    raw = data.get("current_period_end")
    if isinstance(raw, int | float):
        return datetime.fromtimestamp(raw, UTC)
    return None


@router.post("/webhook", response_model=WebhookAckResponse)
async def stripe_webhook(
    request: Request,
    session: SessionDep,
    settings: SettingsDep,
    stripe_signature: str = Header(default="", alias="Stripe-Signature"),
) -> WebhookAckResponse:
    if not settings.stripe_webhook_secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Billing webhooks are not configured on this server yet.",
        )
    payload = await request.body()
    if not stripe_billing.verify_webhook_signature(
        payload, stripe_signature, settings.stripe_webhook_secret
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Webhook signature verification failed.",
        )
    try:
        event = stripe_billing.parse_event(payload)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Webhook payload is not valid JSON.",
        ) from exc

    event_type = event.get("type", "")
    data = event.get("data", {}).get("object", {})
    if not isinstance(data, dict):
        data = {}

    user = await _user_for_event(session, data)
    if user is not None:
        if event_type == "checkout.session.completed":
            customer_id = data.get("customer")
            if isinstance(customer_id, str) and customer_id:
                user.stripe_customer_id = customer_id
            subscription_id = data.get("subscription")
            if isinstance(subscription_id, str) and subscription_id:
                user.stripe_subscription_id = subscription_id
            user.tier = "plus"
        elif event_type in {"customer.subscription.created", "customer.subscription.updated"}:
            user.stripe_subscription_id = data.get("id") or user.stripe_subscription_id
            user.plus_current_period_end = _period_end(data)
            user.tier = "plus" if data.get("status") in PLUS_ACTIVE_STATUSES else "free"
        elif event_type == "customer.subscription.deleted":
            user.tier = "free"
            user.stripe_subscription_id = None
            user.plus_current_period_end = None
        await session.commit()

    return WebhookAckResponse(received=True)

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, status

from app.deps import CurrentUserDep, SessionDep, SettingsDep
from app.schemas.billing import CancelSubscriptionResponse, CheckoutSessionResponse, WebhookAck
from app.services import billing

router = APIRouter(prefix="/v1/billing", tags=["billing"])


@router.post("/checkout-session", response_model=CheckoutSessionResponse)
async def create_checkout_session(
    user: CurrentUserDep,
    session: SessionDep,
    settings: SettingsDep,
) -> CheckoutSessionResponse:
    try:
        billing.require_configured(settings)
    except billing.BillingNotConfigured as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Billing is not configured yet.",
        ) from exc

    customer_id = await billing.get_or_create_customer_id(session, settings, user)
    checkout_url = billing.create_checkout_session_url(settings, customer_id, user.id)
    return CheckoutSessionResponse(checkout_url=checkout_url)


@router.post("/webhook", response_model=WebhookAck)
async def stripe_webhook(
    request: Request,
    session: SessionDep,
    settings: SettingsDep,
) -> WebhookAck:
    payload = await request.body()
    signature = request.headers.get("stripe-signature", "")
    try:
        event = billing.construct_event(payload, signature, settings)
    except billing.WebhookSignatureInvalid as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid webhook signature.",
        ) from exc

    await billing.handle_event(session, event)
    return WebhookAck(received=True)


@router.post("/cancel-subscription", response_model=CancelSubscriptionResponse)
async def cancel_subscription(
    user: CurrentUserDep,
    session: SessionDep,
    settings: SettingsDep,
) -> CancelSubscriptionResponse:
    try:
        billing.require_configured(settings)
    except billing.BillingNotConfigured as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Billing is not configured yet.",
        ) from exc

    try:
        subscription = await billing.cancel_subscription(session, settings, user)
    except billing.NoActiveSubscription as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No active Thrifty Plus subscription to cancel.",
        ) from exc

    return CancelSubscriptionResponse(
        status=subscription["status"],
        cancel_at_period_end=True,
        current_period_end=billing.period_end_datetime(subscription),
    )

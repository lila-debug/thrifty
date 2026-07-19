from __future__ import annotations

import hashlib
import hmac
import json
import time
from collections.abc import AsyncGenerator

import httpx
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import get_settings
from app.models import User
from app.services import stripe_billing

WEBHOOK_SECRET = "whsec_test_secret"


def sign_payload(payload: bytes, secret: str = WEBHOOK_SECRET, timestamp: int | None = None) -> str:
    signed_at = int(time.time()) if timestamp is None else timestamp
    signed = f"{signed_at}.".encode() + payload
    digest = hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()
    return f"t={signed_at},v1={digest}"


def stripe_handler(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/v1/customers":
        return httpx.Response(200, json={"id": "cus_test_lila"})
    if request.url.path == "/v1/checkout/sessions":
        return httpx.Response(
            200,
            json={"id": "cs_test_1", "url": "https://checkout.stripe.com/c/pay/cs_test_1"},
        )
    if request.url.path == "/v1/billing_portal/sessions":
        return httpx.Response(200, json={"url": "https://billing.stripe.com/p/session/test"})
    return httpx.Response(404, json={"error": {"message": "unknown path"}})


@pytest_asyncio.fixture
async def stripe_settings() -> AsyncGenerator[None, None]:
    settings = get_settings()
    saved = (
        settings.stripe_secret_key,
        settings.stripe_price_id_plus,
        settings.stripe_webhook_secret,
    )
    settings.stripe_secret_key = "sk_test_key"
    settings.stripe_price_id_plus = "price_test_plus"
    settings.stripe_webhook_secret = WEBHOOK_SECRET
    stripe_billing.transport = httpx.MockTransport(stripe_handler)
    yield
    (
        settings.stripe_secret_key,
        settings.stripe_price_id_plus,
        settings.stripe_webhook_secret,
    ) = saved
    stripe_billing.transport = None


async def fetch_user(session_factory: async_sessionmaker[AsyncSession]) -> User:
    async with session_factory() as session:
        result = await session.execute(select(User).where(User.email == "lila@example.com"))
        return result.scalar_one()


async def test_checkout_session_returns_503_when_unconfigured(authed_client: AsyncClient) -> None:
    response = await authed_client.post("/v1/billing/checkout-session")
    assert response.status_code == 503


async def test_checkout_session_creates_customer_and_url(
    authed_client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    stripe_settings: None,
) -> None:
    response = await authed_client.post("/v1/billing/checkout-session")
    assert response.status_code == 200
    assert response.json()["url"] == "https://checkout.stripe.com/c/pay/cs_test_1"
    user = await fetch_user(session_factory)
    assert user.stripe_customer_id == "cus_test_lila"


async def test_portal_session_requires_existing_customer(
    authed_client: AsyncClient,
    stripe_settings: None,
) -> None:
    response = await authed_client.post("/v1/billing/portal-session")
    assert response.status_code == 409


async def test_webhook_rejects_bad_signature(
    client: AsyncClient,
    stripe_settings: None,
) -> None:
    payload = json.dumps({"type": "checkout.session.completed"}).encode()
    response = await client.post(
        "/v1/billing/webhook",
        content=payload,
        headers={"Stripe-Signature": "t=123,v1=deadbeef", "Content-Type": "application/json"},
    )
    assert response.status_code == 400


async def test_webhook_rejects_stale_timestamp(
    client: AsyncClient,
    stripe_settings: None,
) -> None:
    payload = json.dumps({"type": "checkout.session.completed"}).encode()
    stale = int(time.time()) - 3600
    response = await client.post(
        "/v1/billing/webhook",
        content=payload,
        headers={
            "Stripe-Signature": sign_payload(payload, timestamp=stale),
            "Content-Type": "application/json",
        },
    )
    assert response.status_code == 400


async def test_webhook_checkout_completed_marks_plus(
    authed_client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    stripe_settings: None,
) -> None:
    user = await fetch_user(session_factory)
    payload = json.dumps(
        {
            "type": "checkout.session.completed",
            "data": {
                "object": {
                    "client_reference_id": user.id,
                    "customer": "cus_test_lila",
                    "subscription": "sub_test_1",
                }
            },
        }
    ).encode()
    response = await authed_client.post(
        "/v1/billing/webhook",
        content=payload,
        headers={"Stripe-Signature": sign_payload(payload), "Content-Type": "application/json"},
    )
    assert response.status_code == 200
    user = await fetch_user(session_factory)
    assert user.tier == "plus"
    assert user.stripe_customer_id == "cus_test_lila"
    assert user.stripe_subscription_id == "sub_test_1"


async def test_webhook_subscription_updated_sets_period_end(
    authed_client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    stripe_settings: None,
) -> None:
    async with session_factory() as session:
        user = await fetch_user(session_factory)
        tracked = await session.get(User, user.id)
        assert tracked is not None
        tracked.stripe_customer_id = "cus_test_lila"
        await session.commit()

    period_end = int(time.time()) + 30 * 24 * 3600
    payload = json.dumps(
        {
            "type": "customer.subscription.updated",
            "data": {
                "object": {
                    "id": "sub_test_1",
                    "customer": "cus_test_lila",
                    "status": "active",
                    "current_period_end": period_end,
                }
            },
        }
    ).encode()
    response = await authed_client.post(
        "/v1/billing/webhook",
        content=payload,
        headers={"Stripe-Signature": sign_payload(payload), "Content-Type": "application/json"},
    )
    assert response.status_code == 200
    user = await fetch_user(session_factory)
    assert user.tier == "plus"
    assert user.plus_current_period_end is not None


async def test_webhook_subscription_deleted_reverts_to_free(
    authed_client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    stripe_settings: None,
) -> None:
    async with session_factory() as session:
        user = await fetch_user(session_factory)
        tracked = await session.get(User, user.id)
        assert tracked is not None
        tracked.stripe_customer_id = "cus_test_lila"
        tracked.stripe_subscription_id = "sub_test_1"
        tracked.tier = "plus"
        await session.commit()

    payload = json.dumps(
        {
            "type": "customer.subscription.deleted",
            "data": {"object": {"id": "sub_test_1", "customer": "cus_test_lila"}},
        }
    ).encode()
    response = await authed_client.post(
        "/v1/billing/webhook",
        content=payload,
        headers={"Stripe-Signature": sign_payload(payload), "Content-Type": "application/json"},
    )
    assert response.status_code == 200
    user = await fetch_user(session_factory)
    assert user.tier == "free"
    assert user.stripe_subscription_id is None


async def test_status_reports_tier_and_configuration(
    authed_client: AsyncClient,
    stripe_settings: None,
) -> None:
    response = await authed_client.get("/v1/billing/status")
    assert response.status_code == 200
    body = response.json()
    assert body["tier"] == "free"
    assert body["plus_active"] is False
    assert body["billing_configured"] is True

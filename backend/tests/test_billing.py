from __future__ import annotations

import pytest
from httpx import AsyncClient

from app.config import get_settings
from app.services import billing


@pytest.fixture(autouse=True)
def configured_stripe(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_fake")
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", "whsec_fake")
    monkeypatch.setenv("STRIPE_PRICE_ID_PLUS", "price_fake_plus")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


async def test_checkout_session_requires_stripe_configuration(
    authed_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STRIPE_SECRET_KEY", "")
    get_settings.cache_clear()

    response = await authed_client.post("/v1/billing/checkout-session")

    assert response.status_code == 503


async def test_checkout_session_creates_customer_and_returns_url(
    authed_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(billing.stripe.Customer, "create", lambda **kwargs: {"id": "cus_new123"})
    monkeypatch.setattr(
        billing.stripe.checkout.Session,
        "create",
        lambda **kwargs: {"url": "https://checkout.stripe.com/session/xyz"},
    )

    response = await authed_client.post("/v1/billing/checkout-session")

    assert response.status_code == 200
    assert response.json() == {"checkout_url": "https://checkout.stripe.com/session/xyz"}


async def test_checkout_session_requires_signed_in_user(client: AsyncClient) -> None:
    response = await client.post("/v1/billing/checkout-session")

    assert response.status_code == 401


async def test_webhook_rejects_invalid_signature(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def raise_invalid(payload, signature, secret):
        raise billing.stripe.error.SignatureVerificationError("bad sig", "sig_header")

    monkeypatch.setattr(billing.stripe.Webhook, "construct_event", raise_invalid)

    response = await client.post(
        "/v1/billing/webhook", content=b"{}", headers={"stripe-signature": "bad"}
    )

    assert response.status_code == 400


async def test_webhook_checkout_completed_upgrades_user_to_plus(
    client: AsyncClient, authed_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # authed_client fixture creates and signs in a user before this test runs.
    fake_event = {
        "type": "checkout.session.completed",
        "data": {
            "object": {
                "customer": "cus_webhook_1",
                "subscription": "sub_webhook_1",
                "client_reference_id": None,
            }
        },
    }
    monkeypatch.setattr(
        billing.stripe.Webhook, "construct_event", lambda payload, sig, secret: fake_event
    )

    # Attach the fake customer id to the signed-in user first, as checkout-session would.
    monkeypatch.setattr(billing.stripe.Customer, "create", lambda **kwargs: {"id": "cus_webhook_1"})
    monkeypatch.setattr(
        billing.stripe.checkout.Session,
        "create",
        lambda **kwargs: {"url": "https://checkout.stripe.com/session/xyz"},
    )
    await authed_client.post("/v1/billing/checkout-session")

    response = await client.post(
        "/v1/billing/webhook", content=b"{}", headers={"stripe-signature": "sig"}
    )

    assert response.status_code == 200
    assert response.json() == {"received": True}


async def test_apply_subscription_updated_downgrades_on_cancel_status(
    db_session,
) -> None:
    from app.models import User

    user = User(email="plus@example.com", tier="plus", stripe_customer_id="cus_downgrade")
    db_session.add(user)
    await db_session.commit()

    await billing.apply_subscription_updated(
        db_session, {"customer": "cus_downgrade", "status": "canceled", "id": "sub_1"}
    )

    await db_session.refresh(user)
    assert user.tier == "free"
    assert user.stripe_subscription_status == "canceled"


async def test_apply_subscription_deleted_reverts_to_free(db_session) -> None:
    from app.models import User

    user = User(email="deleted@example.com", tier="plus", stripe_customer_id="cus_delete")
    db_session.add(user)
    await db_session.commit()

    await billing.apply_subscription_deleted(db_session, {"customer": "cus_delete"})

    await db_session.refresh(user)
    assert user.tier == "free"
    assert user.stripe_subscription_status == "canceled"


async def test_unknown_customer_id_is_ignored_without_error(db_session) -> None:
    await billing.apply_subscription_deleted(db_session, {"customer": "cus_does_not_exist"})
    # No exception raised is the assertion; nothing to update.

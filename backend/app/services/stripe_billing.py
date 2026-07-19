"""Thin async Stripe client for Thrifty Plus billing.

Talks to the Stripe REST API directly with httpx, so the backend stays
free of extra SDK dependencies and every call is easy to fake in tests.
Webhook signatures are verified with Stripe's documented scheme:
the `Stripe-Signature` header carries `t=<unix time>,v1=<hex hmac>` and the
signed payload is `"{t}.{raw body}"` under HMAC-SHA256 with the endpoint secret.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import Any

import httpx

from app.config import Settings

# Tests may swap this for an httpx.MockTransport; None means real HTTP.
transport: httpx.AsyncBaseTransport | None = None

SIGNATURE_TOLERANCE_SECONDS = 300


class StripeError(RuntimeError):
    """Raised when Stripe returns an error response."""


def is_configured(settings: Settings) -> bool:
    return bool(settings.stripe_secret_key and settings.stripe_price_id_plus)


def _client(settings: Settings) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=settings.stripe_api_base,
        auth=(settings.stripe_secret_key, ""),
        timeout=20.0,
        transport=transport,
    )


async def _post(settings: Settings, path: str, data: dict[str, str]) -> dict[str, Any]:
    async with _client(settings) as client:
        response = await client.post(path, data=data)
    if response.status_code >= 400:
        try:
            detail = response.json().get("error", {}).get("message", response.text)
        except (ValueError, AttributeError):
            detail = response.text
        raise StripeError(f"Stripe rejected {path}: {detail}")
    return response.json()


async def create_customer(settings: Settings, email: str, user_id: str) -> str:
    payload = await _post(
        settings,
        "/v1/customers",
        {"email": email, "metadata[thrifty_user_id]": user_id},
    )
    return payload["id"]


async def create_checkout_session(
    settings: Settings, customer_id: str, user_id: str
) -> dict[str, Any]:
    return await _post(
        settings,
        "/v1/checkout/sessions",
        {
            "mode": "subscription",
            "customer": customer_id,
            "client_reference_id": user_id,
            "line_items[0][price]": settings.stripe_price_id_plus,
            "line_items[0][quantity]": "1",
            "success_url": f"{settings.app_base_url}/billing/success",
            "cancel_url": f"{settings.app_base_url}/billing/cancelled",
        },
    )


async def create_portal_session(settings: Settings, customer_id: str) -> dict[str, Any]:
    return await _post(
        settings,
        "/v1/billing_portal/sessions",
        {
            "customer": customer_id,
            "return_url": f"{settings.app_base_url}/billing",
        },
    )


def verify_webhook_signature(
    payload: bytes,
    signature_header: str,
    secret: str,
    tolerance_seconds: int = SIGNATURE_TOLERANCE_SECONDS,
) -> bool:
    timestamp: str | None = None
    candidate_signatures: list[str] = []
    for part in signature_header.split(","):
        key, _, value = part.strip().partition("=")
        if key == "t":
            timestamp = value
        elif key == "v1":
            candidate_signatures.append(value)

    if timestamp is None or not candidate_signatures:
        return False
    try:
        signed_at = int(timestamp)
    except ValueError:
        return False
    if abs(time.time() - signed_at) > tolerance_seconds:
        return False

    signed_payload = f"{timestamp}.".encode() + payload
    expected = hmac.new(secret.encode(), signed_payload, hashlib.sha256).hexdigest()
    return any(hmac.compare_digest(expected, candidate) for candidate in candidate_signatures)


def parse_event(payload: bytes) -> dict[str, Any]:
    event = json.loads(payload)
    if not isinstance(event, dict):
        raise ValueError("Webhook payload must be a JSON object.")
    return event

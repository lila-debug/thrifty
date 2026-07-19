from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel


class CheckoutSessionResponse(BaseModel):
    url: str


class PortalSessionResponse(BaseModel):
    url: str


class BillingStatusResponse(BaseModel):
    tier: str
    plus_active: bool
    current_period_end: datetime | None
    billing_configured: bool


class WebhookAckResponse(BaseModel):
    received: bool

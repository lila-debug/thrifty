from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel


class CheckoutSessionResponse(BaseModel):
    checkout_url: str


class WebhookAck(BaseModel):
    received: bool


class CancelSubscriptionResponse(BaseModel):
    status: str
    cancel_at_period_end: bool
    current_period_end: datetime | None

from __future__ import annotations

from pydantic import BaseModel


class CheckoutSessionResponse(BaseModel):
    checkout_url: str


class WebhookAck(BaseModel):
    received: bool

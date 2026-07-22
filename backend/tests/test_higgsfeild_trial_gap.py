from __future__ import annotations

from datetime import UTC, datetime, timedelta

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Alert, AlertDeliveryLog, Subscription
from app.services.magic_link import as_utc, last_issued_token
from app.services.notifier import build_alert_payload, send_due_alerts

# Literal fixture from the reported gap: a web-Stripe trial that neither
# StoreKit, Play Billing, nor Plaid can see proactively. Manual add is the
# only path that can catch it before the $49 charge posts.
HIGGSFIELD_TRIAL = {
    "service_name": "Higgsfield AI",
    "amount": "49.00",
    "currency": "USD",
    "cadence": "monthly",
    "status": "trial",
    "next_event_kind": "trial_conversion",
    "precision": "exact",
    "notes": "3-day trial, $0 today, 100 credits granted on signup. Web Stripe "
    "checkout, not an App Store or Play Store purchase.",
}


async def test_higgsfeild_web_trial_gets_a_pre_conversion_alert(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    # Sign in, exactly as the app would.
    await client.post("/v1/auth/start", json={"email": "lila@example.com"})
    token = last_issued_token("lila@example.com")
    verified = await client.post("/v1/auth/verify", json={"token": token})
    client.headers.update({"Authorization": f"Bearer {verified.json()['session_token']}"})

    # Register a device token so delivery evidence is real, not "no token".
    await client.post(
        "/v1/notifications/token", json={"platform": "ios", "token": "test-device-token"}
    )

    trial_started_at = datetime.now(UTC)
    converts_at = trial_started_at + timedelta(days=3, seconds=10)

    created = await client.post(
        "/v1/subscriptions",
        json={
            **HIGGSFIELD_TRIAL,
            "trial_ends_at": converts_at.isoformat(),
            "next_event_at": converts_at.isoformat(),
        },
    )
    assert created.status_code == 201, created.text
    print(
        f"\nManual add accepted: {created.json()['service_name']} "
        f"converts {created.json()['next_event_kind']} on {created.json()['next_event_at']}"
    )

    alert_result = await db_session.execute(select(Alert).order_by(Alert.alert_at))
    alerts = list(alert_result.scalars())
    lead_labels = [alert.lead_label for alert in alerts]
    print(f"Scheduled alerts for a 3-day trial: {lead_labels}")

    # T-7 days is physically impossible on a 3-day trial and must not be
    # fabricated. T-3 days, T-24 hours, and T-2 hours are all still in the
    # future relative to signup, so all three must be scheduled.
    assert lead_labels == ["T-3 days", "T-24 hours", "T-2 hours"]
    for alert in alerts:
        assert as_utc(alert.alert_at) < converts_at, (
            "every scheduled alert must fire before conversion"
        )

    subscription = await db_session.get(Subscription, alerts[0].subscription_id)
    assert subscription is not None
    payload = build_alert_payload(subscription, alerts[0])
    print(f"Alert payload the user would see: {payload}")
    assert payload["service_name"] == "Higgsfield AI"
    assert payload["amount"] == "49.00 USD"
    assert payload["next_event_kind"] == "trial_conversion"

    # Fire due alerts as the scheduler would, at the T-24-hours mark, and
    # prove the warning lands a full day before the $49 charge would have
    # posted. On a 3-day trial the T-3-days lead time collapses to "right
    # now", so it is also due by this point — that is correct, not a bug.
    t24_alert = next(alert for alert in alerts if alert.lead_label == "T-24 hours")
    fire_at = as_utc(t24_alert.alert_at) + timedelta(seconds=1)
    sent = await send_due_alerts(db_session, now=fire_at)
    assert sent == 2

    refreshed = await db_session.get(Alert, t24_alert.id)
    assert refreshed is not None
    assert refreshed.status == "sent"

    log_result = await db_session.execute(
        select(AlertDeliveryLog).where(AlertDeliveryLog.alert_id == t24_alert.id)
    )
    log = log_result.scalar_one()
    print(
        f"Delivery outcome: {log.outcome} at {fire_at.isoformat()}, "
        f"{(converts_at - fire_at).total_seconds() / 3600:.1f} hours before the "
        f"$49 charge would post."
    )
    assert log.outcome == "delivered"
    assert fire_at < converts_at

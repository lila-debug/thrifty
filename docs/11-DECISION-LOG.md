# Thrifty Decision Log

## 2026-05-18 — Native iOS First

Decision: build the first client as native iOS with SwiftUI.

Why: iOS is the best first launch path for subscription-app conversion, StoreKit testing is available in Xcode, and the backend contract is already proven with Python tests.

Execution:
- Build iOS first.
- Build Android second.
- Keep the app repo free of Node.js, npm, npx, pnpm, and yarn.

## 2026-05-18 — RevenueCat Later, Not First

Decision: use RevenueCat when Thrifty Plus billing enters scope, but do not add it to Sprint 1.

Why: RevenueCat provides a backend and wrapper around StoreKit and Google Play Billing for in-app purchases and subscriptions. That helps monetise Thrifty Plus across iOS and Android without building full purchase infrastructure ourselves.

Boundary: RevenueCat, StoreKit, and Google Play Billing are for Thrifty's own paid plan. They do not discover every third-party subscription a user has. Discovery still comes from manual add first, then bank/email/provider integrations later.

## 2026-05-18 — Render First For API Deployment

Decision: use Render as the first public API deployment target.

Why: Render has a direct FastAPI deployment path, GitHub integration, managed Postgres, and a simpler first deploy path than a lower-level container platform.

Later option: move to Fly.io if we need more control over regions, Docker runtime shape, or edge placement.

## 2026-05-18 — TestSprite As External QA

Decision: use TestSprite as an external regression checker, not as app infrastructure.

Why: TestSprite's MCP runner uses Node/npx. That is acceptable only outside the app repository. The required app build and QA path remains Python plus native iOS/Android tooling.

Implementation:
- `/v1/auth/test-token` exists only for local/test harnesses.
- The route is hidden unless `ENABLE_TEST_AUTH_TOKENS=true` and `APP_ENV` is `development`, `local`, or `test`.

## 2026-07-22 — Stripe Web Checkout Added Ahead Of Native Billing

Decision: add a Stripe Checkout (web) path to the backend now, instead of waiting for StoreKit/RevenueCat to land with the native iOS app.

Why: the Product Hunt launch and the getthrifty.dev landing page need a working "subscribe" flow before there is a shipped native client to carry StoreKit billing. Stripe pricing was already configured outside the repo; this wires it into the backend so the web funnel can convert immediately.

Scope:
- `POST /v1/billing/checkout-session` creates/reuses a Stripe customer for the signed-in user and returns a Checkout session URL for the Thrifty Plus price (`STRIPE_PRICE_ID_PLUS`).
- `POST /v1/billing/webhook` verifies Stripe's signature and applies `checkout.session.completed`, `customer.subscription.updated`, and `customer.subscription.deleted` to `users.tier`.
- Requires `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, `STRIPE_PRICE_ID_PLUS` (see `.env.example`); the checkout endpoint returns 503 until these are set.

Boundary: this does not replace the StoreKit/Play Billing plan for native apps — it runs in parallel as the pre-launch web funnel. When native billing ships, `tier` stays the single source of truth either path can write to; reconciling a user who pays through both channels is out of scope until that's a real case.

## 2026-07-22 — Cancellation Is Per-Billing-Path, Not One Endpoint

Decision: cancellation is implemented differently per billing path, not as a single shared mechanism.

Why: the PRD requires Thrifty's own paid plan to be "trivially cancellable inside Thrifty" (monetisation trust risk mitigation) — but *how* that happens is dictated by who owns the billing relationship, not by Thrifty's preference.

- **Stripe (Thrifty Plus, web):** Thrifty owns this billing relationship, so it owns cancellation. `POST /v1/billing/cancel-subscription` calls Stripe directly (`cancel_at_period_end=True`) — the user keeps access through the period already paid for; `tier` reverts to `free` when the `customer.subscription.deleted` webhook fires at the real period end.
- **StoreKit (iOS) / Play Billing (Android), once built:** Thrifty does **not** own this billing relationship, and Apple/Google explicitly forbid an app from cancelling a subscription on the user's behalf via API (Apple App Review Guideline 3.1.2). The required and only compliant pattern is a deep link to the platform's own subscription-management screen: `https://apps.apple.com/account/subscriptions` (iOS) and `https://play.google.com/store/account/subscriptions` (Android). No cancel endpoint is needed or possible for these paths — recording this now so it isn't mistakenly scoped as backend work when Phase 08/09 native billing lands.
- **Third-party subscriptions Thrifty only alerts on** (Netflix, Higgsfield, etc.): out of scope entirely. Thrifty has no access to cancel these. The existing `cancel_url` field on `Subscription` links the user to the provider's own cancellation page — Thrifty never claims to cancel on the user's behalf, per the "link to provider's own cancellation page" mitigation already in the PRD's risk table.

## 2026-05-18 — App Intents Later

Decision: do not add App Intents before the core iOS app exists.

First App Intents after the app shell works:
- open upcoming charges;
- add a subscription;
- show the next trial conversion.

---

Based on true events. Sadly.
Canadian Kind, Scottish Strong.
© 2024–2026 Lila Olufemi Abegunrin · Thrifty™ · Trademarks and Patents Pending (CIPO) · REVOLUTIONISING LIFE SINCE 1982™

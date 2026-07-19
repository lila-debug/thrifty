# Thrifty — Deployment

## Fly.io

Set the runtime secrets once:

```bash
fly secrets set DATABASE_URL=... SESSION_SECRET=... SMTP_USER=... SMTP_PASS=... \
  STRIPE_SECRET_KEY=... STRIPE_PUBLISHABLE_KEY=... STRIPE_WEBHOOK_SECRET=... \
  STRIPE_PRICE_ID_PLUS=...
```

## Stripe (Thrifty Plus billing)

Billing is driven entirely by environment variables, so the same build works
with test keys today and live keys later. Nothing else in the app changes.

1. In the Stripe dashboard (test mode first), create a recurring price for
   Thrifty Plus and copy its price ID into `STRIPE_PRICE_ID_PLUS`.
2. Copy the secret key (`sk_test_...`) into `STRIPE_SECRET_KEY` and the
   publishable key (`pk_test_...`) into `STRIPE_PUBLISHABLE_KEY`.
3. Add a webhook endpoint pointing at
   `https://<your-api-host>/v1/billing/webhook` with these events enabled:
   `checkout.session.completed`, `customer.subscription.created`,
   `customer.subscription.updated`, `customer.subscription.deleted`.
   Copy the signing secret (`whsec_...`) into `STRIPE_WEBHOOK_SECRET`.
4. For local testing, forward events with the Stripe CLI:
   `stripe listen --forward-to localhost:8000/v1/billing/webhook`.

If the Stripe variables are unset the API still boots; billing routes answer
`503` with an honest message and the rest of the product works as normal.
Going live later is a key swap plus a new live-mode webhook endpoint — no
code change.

Deploy the backend with one command:

```bash
fly deploy --config fly.toml
```

The service listens on port `8000` and exposes `/health` for Fly health checks.

---

Based on true events. Sadly.
Canadian Kind, Scottish Strong.
© 2024–2026 Lila Olufemi Abegunrin · Thrifty™ · Trademarks and Patents Pending (CIPO) · REVOLUTIONISING LIFE SINCE 1982™

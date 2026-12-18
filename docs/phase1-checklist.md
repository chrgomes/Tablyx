# Phase 1 — Core POS Foundation

| # | Deliverable | Status | Where |
| --- | --- | --- | --- |
| 1 | Project architecture | Done | `docs/architecture.md`, `docs/conventions.md` |
| 2 | PostgreSQL database | Done | `backend/alembic/versions` (schema + RLS/grants) |
| 3 | FastAPI backend | Done | `backend/app` |
| 4 | Angular frontend | Done | `frontend/src/app` |
| 5 | Authentication | Done | email/password + refresh rotation, device credential, PIN sessions, lockouts |
| 6 | Tenant registration | Done | `POST /auth/register`, `/admin/register` |
| 7 | Restaurant registration | Done | `/restaurants`, Business page |
| 8 | Location management | Done | `/locations`, provincial tax defaults |
| 9 | Employee management | Done | employees, roles, permissions, PINs, location access |
| 10 | Device registration | Done | register/disable/revoke, capability report |
| 11 | Menu management | Done | menus per location, categories, ordering |
| 12 | Product management | Done | variants, allergens, dietary tags, location price/availability, quick access |
| 13 | Modifier management | Done | groups with min/max rules, price deltas |
| 14 | POS order-taking | Done | `/pos`: floor, catalog, customisation, ticket, send, hold |
| 15 | Order management | Done | discounts, voids, transfers, manager approval, close, history, audit |
| 16 | Basic table management | Done | areas, drag-and-drop floor plan, live occupancy |

## Verification
* `backend`: `pytest` runs 48 tests covering pricing, auth, RLS isolation, staff guards, devices, menu, and order flows.
* `frontend`: the strict production build passes in CI. `e2e/smoke.mjs` drives the full browser flow (sign-in → register
  terminal → PIN → seat table → customise → send → manager-approved discount → verify totals); run it locally against a seeded stack.

## Deliberate limits in Phase 1
* **No payment capture.** Orders with a balance stay open; only fully settled ($0) orders close. Phase 2 adds cash and Stripe.
* Only the dine-in and takeout channels are enabled; the other channels are modelled and rejected with `channel_unavailable`.
* "Send" marks items as sent. Kitchen tickets, KDS and printers come in Phase 3.
* The POS floor view polls every 20 s. Phase 3 adds push updates.
* No offline mode yet. The menu payload is cached and orders are idempotent, as groundwork for Phase 2/3 offline work.
* Rate limiting is per process.
* No receipts, tips, split bills or table merge/split yet. Those depend on payments (Phase 2).

## Roadmap
2. Stripe Terminal & payments: Connect onboarding, tenders (cash, card-present, Tap to Pay via native shells), split bills, tips, refunds, receipts, webhooks, reconciliation.
3. Kitchen & fulfilment: KDS app, stations and routing, timers, printers, realtime updates.
4. Online, mobile & QR ordering.
5. Catering.
6. Inventory, CRM & employee time.
7. Reporting & analytics.
8. SaaS super-admin and subscriptions.
9. Integrations & commercial launch.

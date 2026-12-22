# Tablyx

Multi-tenant restaurant POS and hospitality management platform for the Canadian market.

- **Backend:** Python 3.13 · FastAPI · SQLAlchemy 2 · Alembic · PostgreSQL 16 (row-level security)
- **Frontend:** Angular 22 · TypeScript (strict) · Bootstrap 5, as one responsive PWA with lazy-loaded areas
- **Payments (Phase 2):** Stripe Terminal (in person) and Stripe Payments (online), through a provider-independent layer

**Status:** Phase 1 (Core POS Foundation), Phase 2 (Stripe Terminal and payments), Phase 3 (kitchen
display, fulfillment and cloud, USB and Bluetooth printers) and Phase 4 (online, mobile and QR ordering; online
payments, couriers and customer messages built but awaiting tests with real test accounts), Phase 5 (catering)
Phase 6 (inventory and recipes, customers and the stamp card, time clock, scheduling, tips and cash drawers) and
Phase 7a (the KPI engine, the live Today dashboard, reports with comparisons and CSV, Excel and PDF exports) and
Phase 7b (kitchen, menu engineering, inventory, front-of-house and labour reports, order accuracy with void reasons
and remakes, a server's own shift summary) and Phase 7c (KPI targets, alerts that fire once per breach in the app and
by email, saved views, scheduled report emails and the daily summary, the locations comparison, marketing spend and
customer acquisition cost) and Phase 7d (sales, staffing and inventory demand forecasts back-tested against a simple
baseline, business insights and day-close anomalies that explain their data and change nothing, and customer
analytics) and Phase 8a (the Tablyx platform portal at `/platform` with two-step sign-in, plans, feature
entitlements, location, device and staff limits, extra allowances, suspension and an append-only platform audit log)
and Phase 8a.1 (invite-only beta sign-up, beta testers free until a date, and a feedback button in the app) and
Phase 8b (a 14-day trial with reminders, read-only accounts that refuse new orders, Tablyx invoices with GST/HST,
payments recorded by hand, and Stripe Billing Checkout, customer portal and webhooks in test mode) and Phase 8c
(nightly usage counts per tenant, platform reports with CSV exports, and support access that the owner grants for a
set time: read-only, every page viewed listed for the owner).
See the checklists in [docs/](docs/) (`phase1-checklist.md` to `phase8c-checklist.md`).

| Doc | Contents |
| --- | --- |
| [docs/architecture.md](docs/architecture.md) | System design, tenancy and security model, domain modules, data model |
| [docs/conventions.md](docs/conventions.md) | Coding, database and API conventions |
| [docs/api.md](docs/api.md) | API contract overview (full schema in [docs/openapi.json](docs/openapi.json)) |
| [docs/phase1-checklist.md](docs/phase1-checklist.md) | Phase 1 scope, status and known limits; roadmap |
| [docs/phase2-checklist.md](docs/phase2-checklist.md) | Phase 2 payments: decisions, status, how to turn on Stripe test mode |
| [docs/phase3-checklist.md](docs/phase3-checklist.md) | Phase 3 kitchen: KDS, routing, pickup board, printers (cloud, USB, Bluetooth), performance |
| [docs/phase4-checklist.md](docs/phase4-checklist.md) | Phase 4 online ordering: portal, accounts, promo codes, QR tables, delivery couriers, messages; what to turn on later |
| [docs/phase5-checklist.md](docs/phase5-checklist.md) | Phase 5 catering: packages, quotes, deposits, production schedule, cancellation policy |
| [docs/phase6-checklist.md](docs/phase6-checklist.md) | Phase 6 inventory, customers & loyalty, time clock, schedule, tips, cash drawers |
| [docs/phase7a-checklist.md](docs/phase7a-checklist.md) | Phase 7a KPI dashboard: business days, KPI definitions, Today, reports, exports, access |
| [docs/phase7b-checklist.md](docs/phase7b-checklist.md) | Phase 7b operations analytics: order accuracy, remakes, kitchen, menu engineering, inventory, front of house, labour, my shift |
| [docs/phase7c-checklist.md](docs/phase7c-checklist.md) | Phase 7c targets, alerts, saved views, scheduled reports, daily summary, locations comparison, marketing spend |
| [docs/phase7d-checklist.md](docs/phase7d-checklist.md) | Phase 7d forecasts, insights, customer analytics, and the 15 acceptance criteria of the KPI dashboard addendum |
| [docs/phase8a-checklist.md](docs/phase8a-checklist.md) | Phase 8a platform portal: staff accounts and two-step sign-in, plans, entitlements, limits, suspension, audit |
| [docs/phase8a1-checklist.md](docs/phase8a1-checklist.md) | Phase 8a.1 beta tester invites, invite-only sign-up, feedback from the apps |
| [docs/phase8b-checklist.md](docs/phase8b-checklist.md) | Phase 8b trials, read-only accounts, invoices, billing by hand, Stripe Billing (test mode) |
| [docs/phase8c-checklist.md](docs/phase8c-checklist.md) | Phase 8c usage counts, platform reports and CSV, consent-based read-only support access |
| [docs/quick-service-checklist.md](docs/quick-service-checklist.md) | Quick service part 1: business types at sign-up, the counter flow, the Solo plan |
| [docs/truck-stops-checklist.md](docs/truck-stops-checklist.md) | Quick service part 2: truck stops, event menus, reports by stop (owner guide on running a truck, acceptance) |
| [docs/offline-cash-checklist.md](docs/offline-cash-checklist.md) | Quick service part 3: cash-only offline mode on one tablet (owner guide, design, acceptance) |

## Repository layout

```
backend/    FastAPI modular monolith (app/), Alembic migrations, tests, scripts/seed_demo.py
frontend/   Angular app: /admin (back office), /pos (terminal), /kds, /board, /order/<slug> (customers), /t/<code> (QR tables); e2e/
docs/       Architecture, conventions, API contract
```

## Local development

### 1. Database

PostgreSQL 16. The app uses **two roles**: an owner for migrations, and a non-owner runtime role, so that
row-level security is enforced on every query.

```sql
CREATE ROLE pos_app   LOGIN PASSWORD 'pos_app';
CREATE ROLE pos_owner LOGIN PASSWORD 'pos_owner' CREATEDB;
CREATE DATABASE restaurant_pos      OWNER pos_owner;
CREATE DATABASE restaurant_pos_test OWNER pos_owner;
```

### 2. Backend

```bash
cd backend
python3.13 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
alembic upgrade head                                   # dev database
alembic -x url=postgresql+psycopg://pos_owner:pos_owner@localhost:5432/restaurant_pos_test upgrade head
pytest                                                 # runs against restaurant_pos_test
uvicorn app.main:app --reload --port 8000              # API docs: http://localhost:8000/api/v1/docs
python scripts/seed_demo.py --email owner@example.com  # demo restaurant, menu, tables, staff PINs
python scripts/reset_demo.py --yes                     # LOCAL dev only: wipe all data and recreate the demo
```

### 3. Frontend

```bash
cd frontend
npm ci
npm start            # http://localhost:4200, with /api proxied to :8000 (proxy.conf.json)
```

### 4. Try it

1. Sign in at `/admin` with the seeded owner (`owner@example.com` / `demo-password-123`).
2. **Devices → Register this device**: this browser becomes a POS terminal.
3. Open `/pos` and enter a staff PIN (seed: server `2222`, manager `1111`).
4. Seat a table, add items, send to the kitchen, and apply a discount (a manager PIN approves it).
5. In another browser (or a private window), sign in to `/admin`, register it as a **Kitchen display**,
   and open `/kds`. Register a third as a **Pickup board** and open `/board`.
6. Open `/platform` for the Tablyx staff portal (`platform@example.com` / `demo-platform-pass`). The first sign-in
   sets up an authenticator app; the backend needs `POS_DATA_ENCRYPTION_KEY` in `.env` for that.
7. Sign-up is by invitation while in beta (`POS_SIGNUP_MODE=invite`). Make an invite link in the portal under
   **Beta invites**, or set `POS_SIGNUP_MODE=open` in `.env` to let anyone sign up.

End-to-end smoke test, with the stack running and demo data seeded:
`node e2e/smoke.mjs http://localhost:4200 owner@example.com demo-password-123` (needs Playwright). Each phase has
its own walkthrough in `frontend/e2e/` (`online`, `takeout`, `catering`, `phase6`, `analytics`, `platform8a`, `beta8a1`, `billing8b`, `support8c`), run the same way.
`beta8a1`, `billing8b` and `support8c` need a platform user that has not set up two-step sign-in, in `PLATFORM_EMAIL` and
`PLATFORM_PASSWORD` (an owner for `billing8b` and `support8c`), and `billing8b` and `support8c` need `DATABASE_URL`
(the schema owner) to end a trial or take the usage counts.

# Architecture

## Overview

```
 Browsers / tablets / phones (PWA)            Native shells (Phase 2: Stripe Terminal SDK)
   /admin  back office  ─┐                      iOS Tap to Pay · Android Tap to Pay · readers
   /pos    terminal     ─┼──  HTTPS JSON  ──►  FastAPI modular monolith  ──►  PostgreSQL 16
   /kds    (Phase 3)    ─┤     /api/v1           (one process, domain modules)   (RLS per tenant)
   /order  (Phase 4)    ─┤
   /platform (Phase 8)  ─┘
```

* **Modular monolith.** One deployable API, organised into domain modules under `backend/app/modules/`
  (auth, tenants, locations & taxes, employees & roles, devices, menu, tables, orders, payments, audit).
  Modules talk to each other through service functions, never through each other's routers. Splitting a
  module out later is possible, but not planned for the MVP.
* **One PWA, separate experiences.** `frontend/src/app/{admin,pos}` are lazily loaded shells that share
  `core/` (API client, sessions, models) and `shared/` (UI components). Each experience ships as its own
  chunk. The customer portal (Phase 4) is the main candidate to become a separate build, for branding
  and bundle size.

## Tenant hierarchy

```
Tenant (company / SaaS customer)        ← isolation boundary, subscription
 └─ Restaurant (brand)                  ← menus, products and modifier groups belong to a restaurant
     └─ Location                        ← province → taxes; devices, tables, orders, staff access
         ├─ Devices (POS terminals)
         ├─ Floor areas → Tables
         ├─ Tax rates (GST/HST/PST/QST…) → tax categories
         └─ Orders → items → modifiers; order taxes
Employees + Roles (tenant-wide; access scoped to locations, or "all locations")
```

## Tenant isolation (defence in depth)

1. Every tenant-owned table has `tenant_id` and a PostgreSQL **row-level security** policy:
   `tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid`.
2. The API connects as `pos_app`, which **does not own** the tables, so the policies always apply.
   Migrations run as `pos_owner`.
3. Each request authenticates, then binds its session to the tenant. A SQLAlchemy `after_begin` hook
   runs `set_config('app.tenant_id', …, true)` at the start of every transaction, so commits inside a
   request never lose the tenant context.
4. Without a tenant context a query returns no rows, and writes into another tenant fail inside
   PostgreSQL. Tests cover both cases (`tests/test_isolation.py`).
5. Sign-in starts before the tenant is known. A narrow `SECURITY DEFINER` function
   (`auth_resolve_employee_email`) maps an email to `(employee_id, tenant_id)` only.
6. Rows of another tenant are indistinguishable from missing rows (404).

## Authentication and authorization

| Who | How | Token |
| --- | --- | --- |
| Back office | email + password (argon2id), lockout after 5 failures | 15-min JWT access token in memory; rotating refresh token in an HttpOnly, SameSite=Strict cookie scoped to `/api/v1/auth`. Reusing a rotated token revokes the whole chain. |
| Terminal (device) | registered by a manager signed in on the device | long-lived signed device credential in an HttpOnly cookie. Revocable: its id hash is stored, and disabling the device ends its sessions at once. |
| Staff on a terminal | PIN (4–8 digits) on a registered device | POS-scope JWT bound to the device and its location; auto-lock after 5 idle minutes; per-device PIN lockout. |

* **PINs** are stored as a keyed HMAC (server-side pepper, scoped to the tenant). This keeps them unique
  per tenant and allows an indexed lookup, while a leaked table alone cannot be reversed.
* **Permissions** are codes (`app/core/permissions.py`) grouped into roles. Five system roles are seeded
  per tenant (Owner, Manager, Server, Cashier, Kitchen). Custom roles are supported.
* **Escalation guards:** nobody can grant permissions or all-location access they do not hold. The Owner
  role is immutable, and the last owner-level account cannot be deactivated or demoted.
* **Manager approval:** voids, discounts and transfers need the permission. Without it, the request can
  carry a manager's PIN. The approver is checked server-side and recorded in the audit log.

## Orders

All ordering channels go through `modules/orders/service.py`, so pricing and rules live in one place.

* **Snapshots:** order lines copy the name, price, modifiers and tax category, so menu edits never change history.
* **Pricing** (`orders/pricing.py`, pure functions, integer cents):
  * Menu prices are tax-exclusive.
  * An order discount is allocated across tax categories by largest remainder.
  * Each tax rate is applied once to its aggregated base and rounded half-up.
* **Concurrency:** mutations take `SELECT … FOR UPDATE` on the order, and `version` is an optimistic-lock
  column (a conflict returns 409).
* **Idempotency:** `client_order_id` is unique per tenant. Retries return the original order; this is
  also the basis for offline sync later.
* **Lifecycle:** `open ⇄ held → closed | voided`. Items go `pending → sent → (voided)`. Pending items can
  be edited freely. Sent items can only be voided, with a reason and permission.
* **Tables:** occupancy is derived from open orders and never stored, so it cannot drift.
* **Payments:** Phase 1 has no payment capture. `paid_cents` and `payment_status` exist, but an order
  closes only when nothing is owed (for example, fully comped).

## Canadian tax

Each tenant gets three tax categories (prepared food & beverages, alcohol, zero-rated/exempt). Each new
location gets its province's default rates, flagged `needs_review`:

* GST 5%; HST: ON 13%, NS 14%, NB/NL/PE 15%
* QC: GST + QST 9.975%
* BC: GST + PST 10% (alcohol only)
* MB: GST + RST 7%
* SK: GST + PST 6% (food) + LCT 10% (alcohol)

Owners or their accountants confirm or edit the rates in the back office. Rules that are not flat rates
are documented but not automated yet, for example Ontario's point-of-sale rebate on prepared food of
$4 or less.

## Payments (prepared, not implemented)

`modules/payments/provider.py` defines the provider interface (card-present intent, online intent,
capture, cancel, refund, retrieve, webhook verification), and its docstring records the Phase 2 rules:

* No card data ever reaches our systems.
* Only provider responses or signed webhooks mark a payment as succeeded.
* Every provider call carries an idempotency key.
* Payment records are append-only.
* Each restaurant has its own Stripe Connect account, set up after legal review.

Browser NFC cannot accept cards. Tap to Pay and readers come through native shells running the Stripe
Terminal SDK. Devices already record their payment, NFC, reader and printer capabilities for that.

## Audit

`audit_logs` is append-only (the runtime role has no UPDATE or DELETE grant). Each audit row is written
in the same transaction as the change it records. Logged events include sign-ins, failed sign-ins and
PIN attempts, staff and role changes, device registration and revocation, menu changes, item and order
voids, discounts, transfers and closes.

## Security headers and transport

* HSTS (when secure cookies are on), `X-Content-Type-Options`, `X-Frame-Options: DENY`,
  `Referrer-Policy: no-referrer`, `Cache-Control: no-store` on API responses.
* CORS is restricted to configured origins.
* Production refuses to start with development secrets or with insecure cookies.
* Rate limiting on sign-in, PIN and sign-up is in-process. Use a shared store such as Redis when running
  more than one instance.

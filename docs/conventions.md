# Conventions

## Backend
* Python 3.13, type hints throughout, Pydantic v2 schemas, SQLAlchemy 2 typed mappings.
* Module layout: `app/modules/<domain>/{router.py, schemas.py, service.py}`.
  * Routers do HTTP concerns and permission checks.
  * Services hold business rules shared across routers or channels.
* Every write endpoint does its work, records an audit row and calls `ctx.db.commit()` once.
* Permission checks: `Depends(require(P.X))` for back-office endpoints, `Depends(require_pos(...))` for terminal-only endpoints.
* Errors: raise `AppError` subclasses (`NotFound`, `Conflict`, `Forbidden`…) with a stable `code`.
  Clients switch on `code`, never on `message`.

## Database
* UUID primary keys (`gen_random_uuid()` server default); `created_at` / `updated_at` as `timestamptz`.
* Every tenant-owned table carries `tenant_id` (indexed) and the `tenant_isolation` RLS policy.
  New tenant tables must be added to the RLS migration list and covered by a test.
* Money: `BIGINT` cents. Rates: `NUMERIC(7,4)` percent. Never use floats for money.
* Enums are stored as `VARCHAR` with CHECK constraints (`native_enum=False`), so adding a value needs no type migration.
* Naming convention for constraints and indexes: see `app/models/base.py`. Schema changes go only through Alembic
  revisions (`alembic revision --autogenerate`, then review the generated file).
* Orders keep snapshots of what was sold. Child FKs to the catalog are `SET NULL`.

## API
* Base path `/api/v1`; JSON with `snake_case` fields; ISO-8601 UTC timestamps; money as integer `*_cents`.
* Error envelope: `{"error": {"code", "message", "details"}}`. 422 is used for schema validation, 400 for business rules,
  409 for state conflicts, and 404 for missing or other-tenant resources.
* Lists of configuration data are unpaginated. Orders and the audit log are paginated with `limit`/`offset` and return `{items, total}`.
* PATCH means partial update: omitted fields are untouched, and nested lists (variants, modifiers, links) are replaced as a whole.
  Nested items keep their `id` to be updated in place.

## Frontend
* Standalone components, signals, built-in control flow (`@if` / `@for`), and strict TypeScript and templates.
* `core/`: API client (`Api.admin`, `Api.pos`, `Api.anon`), sessions, guards, interceptor and models that mirror the API schemas.
  `shared/`: presentational components (money pipe, modal, PIN pad, toasts, order detail).
* Feature areas are lazy-loaded route trees: `admin/`, `pos/`, and later `kds/`, `order/`, `platform/`.
* Touch-first: targets of 44 px or more on the POS, no hover-only affordances, works from phone to desktop widths.
* No Bootstrap JS; modals and toasts are Angular components using Bootstrap classes.

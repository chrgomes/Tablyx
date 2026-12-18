# API contract (v1)

The authoritative schema is [`openapi.json`](openapi.json), generated from the code. While the API runs in
non-production mode, interactive docs are served at `/api/v1/docs`. To regenerate the schema:

```bash
cd backend && python -c "import json; from app.main import app; json.dump(app.openapi(), open('../docs/openapi.json','w'), indent=1)"
```

Auth column: **anon** = public; **cookie** = device or refresh cookie; **any** = any signed-in user;
**perm** = permission code; **POS** = PIN session on a registered terminal.

| Area | Endpoint | Auth |
| --- | --- | --- |
| Auth | `POST /auth/register` (sign-up: tenant, restaurant, location, owner) | anon |
| | `POST /auth/login` · `POST /auth/refresh` · `POST /auth/logout` | anon / cookie |
| | `POST /auth/pin-login` | device cookie |
| | `GET /auth/me` | any |
| Tenant | `GET/PATCH /tenant` · `GET/POST /restaurants` · `GET/PATCH /restaurants/{id}` | any / `tenant.manage` |
| Locations | `GET/POST /locations` · `GET/PATCH /locations/{id}` | any / `locations.manage` |
| Taxes | `GET/POST /tax-categories` · `PATCH/DELETE /tax-categories/{id}` | any / `taxes.manage` |
| | `GET/POST /locations/{id}/tax-rates` · `PATCH/DELETE /tax-rates/{id}` | any / `taxes.manage` |
| Staff | `GET /permissions` · `GET/POST /roles` · `PATCH/DELETE /roles/{id}` | any / `roles.manage` |
| | `GET/POST /employees` · `GET/PATCH /employees/{id}` · `PUT/DELETE /employees/{id}/pin` | `employees.manage` |
| Devices | `POST /devices/register` (sets device cookie) · `GET /devices` · `GET/PATCH /devices/{id}` · `POST /devices/{id}/revoke` | `devices.manage` |
| | `GET /devices/current` · `POST /devices/current/heartbeat` · `POST /devices/current/forget` | device cookie |
| Menu | `GET/POST /menus` · `GET/PATCH/DELETE /menus/{id}` · `POST /menus/{id}/categories` · `PATCH/DELETE /categories/{id}` | any / `menu.manage` |
| | `GET/POST /products` · `GET/PATCH/DELETE /products/{id}` | any / `menu.manage` |
| | `GET/POST /modifier-groups` · `GET/PATCH/DELETE /modifier-groups/{id}` | any / `menu.manage` |
| Floor | `GET/POST /locations/{id}/floor-areas` · `PATCH/DELETE /floor-areas/{id}` | any / `tables.manage` |
| | `GET/POST /locations/{id}/tables` · `PUT /locations/{id}/tables/layout` · `PATCH/DELETE /tables/{id}` | any / `tables.manage` |
| POS | `GET /pos/menu` · `GET /pos/tables` · `GET /pos/floor-areas` · `GET /pos/staff` | POS |
| Orders | `GET /orders` (filters, paginated) · `GET /orders/{id}` | any (own orders unless `orders.view_all`) |
| | `POST /orders` (idempotent on `client_order_id`) · `PATCH /orders/{id}` | POS + `orders.create` |
| | `POST /orders/{id}/items` · `PATCH/DELETE /orders/{id}/items/{item}` (pending items only) | POS |
| | `POST /orders/{id}/items/{item}/void` | POS + `orders.void` or approval |
| | `POST /orders/{id}/send` · `/hold` · `/resume` · `/close` | POS |
| | `POST /orders/{id}/discount` · `/discount/remove` | POS + `orders.discount` or approval |
| | `POST /orders/{id}/transfer` | POS + `orders.transfer` or approval |
| | `POST /orders/{id}/void` | POS + `orders.void` or approval |
| Audit | `GET /audit-logs` | `audit.view` |
| Health | `GET /health` | anon |

**Approval:** endpoints marked "or approval" accept `"approval": {"pin": "…"}`. Without the permission or
a valid approval, they return 403 with code `approval_required` or `approval_invalid`.

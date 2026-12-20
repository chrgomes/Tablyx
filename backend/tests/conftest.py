import os
import uuid

os.environ.setdefault("POS_ENVIRONMENT", "test")
os.environ.setdefault("POS_DATABASE_URL", "postgresql+psycopg://pos_app:pos_app@localhost:5432/restaurant_pos_test")
os.environ.setdefault("POS_MIGRATION_DATABASE_URL",
                      "postgresql+psycopg://pos_owner:pos_owner@localhost:5432/restaurant_pos_test")
os.environ["POS_COOKIE_SECURE"] = "false"  # the test client talks plain http
# Existing tests use every feature; plan limits and features are tested explicitly (test_platform_8a.py).
os.environ.setdefault("POS_SIGNUP_PLAN", "group")
os.environ.setdefault("POS_SIGNUP_MODE", "open")  # most tests sign up freely; the invite tests switch it
os.environ.setdefault("POS_DATA_ENCRYPTION_KEY", "tUyQDpWaXzyFjexBm7ZzfMV3jtOuDRhrxgAX9TtL0K0=")  # test-only key

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import bindparam, create_engine, text  # noqa: E402

from app.core.ratelimit import (  # noqa: E402
    feedback_limiter,
    invite_lookup_limiter,
    login_limiter,
    pin_limiter,
    register_limiter,
)
from app.main import app  # noqa: E402
from app.models import Base  # noqa: E402
from app.modules.platform.auth import platform_login_limiter  # noqa: E402
from app.modules.platform.plans import DEFAULT_PLANS  # noqa: E402

API = "/api/v1"
owner_engine = create_engine(os.environ["POS_MIGRATION_DATABASE_URL"])


@pytest.fixture(autouse=True)
def clean_db():
    tables = ", ".join(t.name for t in Base.metadata.sorted_tables if t.name != "plans")
    with owner_engine.begin() as c:
        c.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
        reset_plans(c)
    for limiter in (login_limiter, pin_limiter, register_limiter, platform_login_limiter, invite_lookup_limiter,
                    feedback_limiter):
        limiter.reset()
    yield


def reset_plans(conn) -> None:  # noqa: ANN001
    """The plan catalogue is reference data: kept between tests, reset to its defaults (tests may edit plans)."""
    import json

    cols = list(DEFAULT_PLANS[0])
    conn.execute(text("DELETE FROM plans WHERE code NOT IN :codes").bindparams(bindparam("codes", expanding=True)),
                 {"codes": [p["code"] for p in DEFAULT_PLANS]})
    for p in DEFAULT_PLANS:
        conn.execute(text(f"INSERT INTO plans ({', '.join(cols)}) VALUES ({', '.join(':' + c for c in cols)}) "
                          f"ON CONFLICT (code) DO UPDATE SET {', '.join(f'{c} = EXCLUDED.{c}' for c in cols[1:])}"),
                     {**p, "features": json.dumps(p["features"])})


def new_client() -> TestClient:
    return TestClient(app, base_url="http://testserver")


@pytest.fixture
def client() -> TestClient:
    return new_client()


def ok(resp, status: int = 200):
    assert resp.status_code == status, f"{resp.status_code}: {resp.text}"
    return resp.json() if resp.content else None


class Tenant:
    """A registered tenant with an owner session (admin scope)."""

    def __init__(self, client: TestClient, province: str = "ON", email: str | None = None):
        self.client = client
        self.email = email or f"owner-{uuid.uuid4().hex[:8]}@example.com"
        self.password = "correct-horse-battery"
        tok = ok(client.post(f"{API}/auth/register", json={
            "company_name": "Maple Group Inc.", "restaurant_name": "Maple Bistro", "owner_first_name": "Olive",
            "owner_last_name": "Owner", "email": self.email, "password": self.password,
            "location_name": "Downtown", "province": province, "city": "Toronto",
        }), 201)
        self.h = {"Authorization": f"Bearer {tok['access_token']}"}
        self.me = self.get("/auth/me")
        self.restaurant_id = self.get("/restaurants")[0]["id"]
        self.location_id = self.get("/locations")[0]["id"]
        self.tax_cats = {c["code"]: c["id"] for c in self.get("/tax-categories")}
        self.roles = {r["name"]: r["id"] for r in self.get("/roles")}

    def get(self, path, status=200, **kw):
        return ok(self.client.get(API + path, headers=self.h, **kw), status)

    def post(self, path, json=None, status=200):
        return ok(self.client.post(API + path, json=json, headers=self.h), status)

    def patch(self, path, json, status=200):
        return ok(self.client.patch(API + path, json=json, headers=self.h), status)

    def put(self, path, json, status=200):
        return ok(self.client.put(API + path, json=json, headers=self.h), status)

    def delete(self, path, status=204):
        return ok(self.client.delete(API + path, headers=self.h), status)

    def employee(self, role: str, pin: str, first_name: str = "Sam", location_ids=None, **extra) -> dict:
        return self.post("/employees", {"first_name": first_name, "role_id": self.roles[role], "pin": pin,
                                        "location_ids": location_ids if location_ids is not None else [self.location_id],
                                        **extra}, 201)

    def terminal(self, location_id: str | None = None, name: str = "Till 1") -> "Terminal":
        """Register a fresh 'browser' as a POS terminal (an owner signs in on it to register)."""
        c = new_client()
        ok(c.post(f"{API}/devices/register", headers=self.h,
                  json={"name": name, "location_id": location_id or self.location_id,
                        "capabilities": {"category": "tablet", "os_name": "iPadOS"}}), 201)
        return Terminal(c)

    def simple_menu(self) -> dict:
        """Burger (food, $12.50, required 'Doneness' + optional 'Extras'), Coffee (S/L variants), Beer (alcohol)."""
        doneness = self.post("/modifier-groups", {
            "restaurant_id": self.restaurant_id, "name": "Doneness", "min_select": 1, "max_select": 1,
            "modifiers": [{"name": "Medium"}, {"name": "Well done"}]}, 201)
        extras = self.post("/modifier-groups", {
            "restaurant_id": self.restaurant_id, "name": "Extras", "min_select": 0, "max_select": None,
            "modifiers": [{"name": "Bacon", "price_delta_cents": 250}, {"name": "Cheese", "price_delta_cents": 150}]},
            201)
        burger = self.post("/products", {
            "restaurant_id": self.restaurant_id, "tax_category_id": self.tax_cats["food"], "name": "Burger",
            "base_price_cents": 1250, "is_quick_access": True,
            "modifier_group_ids": [doneness["id"], extras["id"]]}, 201)
        coffee = self.post("/products", {
            "restaurant_id": self.restaurant_id, "tax_category_id": self.tax_cats["food"], "name": "Coffee",
            "variants": [{"name": "Small", "price_cents": 250, "is_default": True}, {"name": "Large", "price_cents": 325}]},
            201)
        beer = self.post("/products", {
            "restaurant_id": self.restaurant_id, "tax_category_id": self.tax_cats["alcohol"], "name": "Lager",
            "base_price_cents": 800}, 201)
        menu = self.post("/menus", {"restaurant_id": self.restaurant_id, "name": "All day",
                                    "location_ids": [self.location_id]}, 201)
        mains = self.post(f"/menus/{menu['id']}/categories", {"name": "Mains", "product_ids": [burger["id"]]}, 201)
        drinks = self.post(f"/menus/{menu['id']}/categories",
                           {"name": "Drinks", "product_ids": [coffee["id"], beer["id"]]}, 201)
        return {"doneness": doneness, "extras": extras, "burger": burger, "coffee": coffee, "beer": beer,
                "menu": menu, "mains": mains, "drinks": drinks}


class Terminal:
    """A registered device (holds the HttpOnly device cookie) with an optional PIN session."""

    def __init__(self, client: TestClient):
        self.client = client
        self.h: dict = {}

    def login(self, pin: str, status: int = 200):
        r = self.client.post(f"{API}/auth/pin-login", json={"pin": pin})
        data = ok(r, status)
        if status == 200:
            self.h = {"Authorization": f"Bearer {data['access_token']}"}
        return data

    def get(self, path, status=200, **kw):
        return ok(self.client.get(API + path, headers=self.h, **kw), status)

    def post(self, path, json=None, status=200):
        return ok(self.client.post(API + path, json=json, headers=self.h), status)

    def patch(self, path, json, status=200):
        return ok(self.client.patch(API + path, json=json, headers=self.h), status)

    def put(self, path, json, status=200):
        return ok(self.client.put(API + path, json=json, headers=self.h), status)

    def delete(self, path, status=200):
        return ok(self.client.delete(API + path, headers=self.h), status)


@pytest.fixture
def tenant(client) -> Tenant:
    return Tenant(client)

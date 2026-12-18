"""Create a demo tenant through the public API (run against a dev server).

    python scripts/seed_demo.py [--base http://localhost:8000]

Prints the owner credentials and staff PINs. Uses only API calls, so it exercises the same
validation and audit paths as the admin UI.
"""
import argparse
import sys
import uuid

import httpx


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:8000")
    ap.add_argument("--email", default=f"owner+{uuid.uuid4().hex[:6]}@example.com")
    ap.add_argument("--password", default="demo-password-123")
    args = ap.parse_args()
    c = httpx.Client(base_url=f"{args.base}/api/v1", timeout=30)

    def call(method: str, path: str, **kw):
        r = c.request(method, path, **kw)
        if r.status_code >= 400:
            sys.exit(f"{method} {path} -> {r.status_code} {r.text}")
        return r.json() if r.content else None

    tok = call("POST", "/auth/register", json={
        "company_name": "Northern Table Hospitality", "restaurant_name": "Maple & Ember", "owner_first_name": "Olivia",
        "owner_last_name": "Tremblay", "email": args.email, "password": args.password,
        "location_name": "King Street", "province": "ON", "city": "Toronto", "address_line1": "100 King St W",
        "postal_code": "M5X 1A9"})
    c.headers["Authorization"] = f"Bearer {tok['access_token']}"
    rest = call("GET", "/restaurants")[0]["id"]
    # Sample registration number in CRA format so receipts show where it goes; replace with the real one.
    call("PATCH", f"/restaurants/{rest}", json={"gst_hst_number": "123456789RT0001"})
    loc = call("GET", "/locations")[0]["id"]
    cats = {x["code"]: x["id"] for x in call("GET", "/tax-categories")}
    roles = {x["name"]: x["id"] for x in call("GET", "/roles")}

    def group(name, mn, mx, mods):
        return call("POST", "/modifier-groups", json={"restaurant_id": rest, "name": name, "min_select": mn,
                                                      "max_select": mx, "modifiers": mods})["id"]

    doneness = group("Doneness", 1, 1, [{"name": n} for n in ("Rare", "Medium rare", "Medium", "Well done")])
    side = group("Side", 1, 1, [{"name": "Fries"}, {"name": "Salad"}, {"name": "Sweet potato fries", "price_delta_cents": 200}])
    extras = group("Extras", 0, None, [{"name": "Bacon", "price_delta_cents": 250}, {"name": "Aged cheddar", "price_delta_cents": 175},
                                       {"name": "Avocado", "price_delta_cents": 200}])
    milk = group("Milk", 0, 1, [{"name": "Oat milk", "price_delta_cents": 75}, {"name": "Almond milk", "price_delta_cents": 75}])

    def product(name, cents, cat="food", **kw):
        return call("POST", "/products", json={"restaurant_id": rest, "tax_category_id": cats[cat], "name": name,
                                               "base_price_cents": cents, **kw})["id"]

    mains = [
        product("Ember Burger", 1895, is_quick_access=True, modifier_group_ids=[doneness, side, extras],
                allergens=["gluten", "dairy"]),
        product("Steak Frites", 3200, modifier_group_ids=[doneness, side]),
        product("Wild Mushroom Risotto", 2400, dietary_tags=["vegetarian"], allergens=["dairy"]),
        product("Fish & Chips", 2200, is_quick_access=True, allergens=["fish", "gluten"]),
    ]
    starters = [product("Poutine", 1200, is_quick_access=True, allergens=["dairy"]),
                product("Caesar Salad", 1400, allergens=["egg", "fish", "dairy"]),
                product("Soup of the Day", 900)]
    drinks = [
        product("Coffee", 0, is_quick_access=True, modifier_group_ids=[milk],
                variants=[{"name": "Small", "price_cents": 275, "is_default": True}, {"name": "Large", "price_cents": 350}]),
        product("Sparkling Water", 450),
        product("House Lager", 850, cat="alcohol", is_quick_access=True),
        product("Glass of Red", 1300, cat="alcohol"),
    ]
    desserts = [product("Butter Tart", 650, is_quick_access=True, allergens=["gluten", "dairy", "egg"]),
                product("Maple Crème Brûlée", 1100, allergens=["dairy", "egg"])]

    menu = call("POST", "/menus", json={"restaurant_id": rest, "name": "All Day", "location_ids": [loc]})["id"]
    category = {}
    for i, (name, color, ids) in enumerate([("Starters", "#f0ad4e", starters), ("Mains", "#d9534f", mains),
                                            ("Drinks", "#5bc0de", drinks), ("Desserts", "#9b59b6", desserts)]):
        category[name] = call("POST", f"/menus/{menu}/categories",
                              json={"name": name, "color": color, "sort_order": i, "product_ids": ids})["id"]
    seed_kitchen(call, loc, category, fryer=[starters[0], mains[3]], no_kitchen=[drinks[2], drinks[3]])

    dining = call("POST", f"/locations/{loc}/floor-areas", json={"name": "Dining room"})["id"]
    patio = call("POST", f"/locations/{loc}/floor-areas", json={"name": "Patio", "sort_order": 1})["id"]
    for i in range(1, 9):
        call("POST", f"/locations/{loc}/tables", json={
            "label": str(i), "area_id": dining, "seats": 4 if i % 3 else 6, "shape": "round" if i % 2 else "square",
            "pos_x": ((i - 1) % 4) * 3, "pos_y": ((i - 1) // 4) * 3, "width": 2, "height": 2})
    for i in range(1, 5):
        call("POST", f"/locations/{loc}/tables", json={"label": f"P{i}", "area_id": patio, "seats": 2,
                                                       "pos_x": (i - 1) * 3, "pos_y": 0, "width": 2, "height": 2})

    staff = [("Marc", "Manager", "1111"), ("Sophie", "Server", "2222"), ("Liam", "Server", "3333"), ("Ava", "Cashier", "4444")]
    for first, role, pin in staff:
        call("POST", "/employees", json={"first_name": first, "role_id": roles[role], "pin": pin, "location_ids": [loc]})
    owner_id = call("GET", "/auth/me")["employee_id"]
    call("PUT", f"/employees/{owner_id}/pin", json={"pin": "0000"})

    print(f"Owner sign-in : {args.email} / {args.password}  (POS PIN 0000)")
    for first, role, pin in staff:
        print(f"  {role:<8} {first:<7} PIN {pin}")
    print("Next: sign in to /admin on the terminal, open Devices > Register this device, then go to /pos.")


def seed_kitchen(call, loc: str, category: dict[str, str], fryer: list[str], no_kitchen: list[str]) -> None:  # noqa: ANN001
    """Kitchen stations and routing: starters/mains on the grill, poutine & fish on the fryer, drinks at the
    bar (beer and wine are poured at the till, not sent), desserts at the pastry station."""
    station = {}
    for i, (name, kind, color) in enumerate([("Grill", "grill", "#d9534f"), ("Fryer", "fryer", "#f0ad4e"),
                                             ("Bar", "beverage", "#5bc0de"), ("Pastry", "dessert", "#9b59b6")]):
        station[name] = call("POST", "/kitchen-stations", json={"location_id": loc, "name": name, "kind": kind,
                                                                "color": color, "sort_order": i + 1})["id"]
    routes = [{"category_id": category["Starters"], "station_id": station["Grill"]},
              {"category_id": category["Mains"], "station_id": station["Grill"]},
              {"category_id": category["Drinks"], "station_id": station["Bar"]},
              {"category_id": category["Desserts"], "station_id": station["Pastry"]}]
    routes += [{"product_id": pid, "station_id": station["Fryer"]} for pid in fryer]
    routes += [{"product_id": pid, "station_id": None} for pid in no_kitchen]
    call("PUT", f"/locations/{loc}/kitchen-routes", json={"routes": routes})


if __name__ == "__main__":
    main()

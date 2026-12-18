from conftest import Tenant


def test_menu_structure_and_pos_payload(tenant: Tenant):
    m = tenant.simple_menu()
    menu = tenant.get(f"/menus/{m['menu']['id']}")
    assert [c["name"] for c in menu["categories"]] == ["Mains", "Drinks"]
    assert menu["categories"][1]["product_ids"] == [m["coffee"]["id"], m["beer"]["id"]]
    burger = tenant.get(f"/products/{m['burger']['id']}")
    assert burger["category_ids"] == [m["mains"]["id"]]
    assert burger["modifier_group_ids"] == [m["doneness"]["id"], m["extras"]["id"]]

    tenant.employee("Server", "1234")
    term = tenant.terminal()
    term.login("1234")
    payload = term.get("/pos/menu")
    assert {p["name"] for p in payload["products"]} == {"Burger", "Coffee", "Lager"}
    coffee = next(p for p in payload["products"] if p["name"] == "Coffee")
    assert [v["name"] for v in coffee["variants"]] == ["Small", "Large"]
    assert {g["name"] for g in payload["modifier_groups"]} == {"Doneness", "Extras"}


def test_location_override_price_and_availability(tenant: Tenant):
    m = tenant.simple_menu()
    tenant.patch(f"/products/{m['burger']['id']}", {"location_overrides": [
        {"location_id": tenant.location_id, "price_cents": 1400, "is_available": True}]})
    tenant.patch(f"/products/{m['beer']['id']}", {"location_overrides": [
        {"location_id": tenant.location_id, "is_available": False}]})
    tenant.employee("Server", "1234")
    term = tenant.terminal()
    term.login("1234")
    products = {p["name"]: p for p in term.get("/pos/menu")["products"]}
    assert products["Burger"]["price_cents"] == 1400
    assert "Lager" not in products


def test_menu_not_linked_to_location_is_not_offered(tenant: Tenant):
    m = tenant.simple_menu()
    tenant.patch(f"/menus/{m['menu']['id']}", {"location_ids": []})
    tenant.employee("Server", "1234")
    term = tenant.terminal()
    term.login("1234")
    assert term.get("/pos/menu")["products"] == []


def test_variant_and_modifier_upserts(tenant: Tenant):
    m = tenant.simple_menu()
    coffee = m["coffee"]
    small, large = coffee["variants"]
    upd = tenant.patch(f"/products/{coffee['id']}", {"variants": [
        {"id": large["id"], "name": "Large", "price_cents": 350},
        {"name": "Medium", "price_cents": 300, "is_default": True}]})
    assert [(v["name"], v["price_cents"], v["is_default"]) for v in upd["variants"]] == [
        ("Large", 350, False), ("Medium", 300, True)]
    assert upd["variants"][0]["id"] == large["id"]
    tenant.patch(f"/products/{coffee['id']}", {"variants": [
        {"name": "A", "price_cents": 1, "is_default": True}, {"name": "B", "price_cents": 1, "is_default": True}]},
        status=422)
    g = tenant.patch(f"/modifier-groups/{m['extras']['id']}", {"min_select": 0, "max_select": 2, "modifiers": [
        {"id": m["extras"]["modifiers"][0]["id"], "name": "Bacon", "price_delta_cents": 300}]})
    assert [(x["name"], x["price_delta_cents"]) for x in g["modifiers"]] == [("Bacon", 300)]
    tenant.patch(f"/modifier-groups/{m['extras']['id']}", {"min_select": 3, "max_select": 2}, status=400)


def test_product_validation(tenant: Tenant):
    base = {"restaurant_id": tenant.restaurant_id, "tax_category_id": tenant.tax_cats["food"], "name": "X"}
    tenant.post("/products", {**base, "base_price_cents": -1}, status=422)
    tenant.post("/products", {**base, "image_url": "http://insecure.example/x.png"}, status=422)
    tenant.post("/products", {**base, "sku": "S1"}, status=201)
    tenant.post("/products", {**base, "sku": "S1"}, status=409)
    found = tenant.get("/products", params={"q": "s1"})
    assert len(found) == 1
    tenant.delete(f"/tax-categories/{tenant.tax_cats['food']}", status=409)

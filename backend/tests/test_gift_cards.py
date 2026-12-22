"""Café gift cards: sold at the counter, active once paid, spent like cash, refunded back onto the card."""
from conftest import Tenant
from test_analytics import cards, report
from test_payments import cid, pay, sent_order, shop, stripe  # noqa: F401  (fixtures)


def sell(term, order_id, amount, code=None, status=201):
    return term.post(f"/orders/{order_id}/gift-cards", {"amount_cents": amount, "code": code}, status=status)


def check(term, code):
    return term.post("/pos/gift-cards/check", {"code": code})


def test_gift_card_life(shop, client):
    term, m, t = shop["term"], shop["m"], shop["tenant"]
    # a $25 card with a new code, plus a coffee: the card is not taxed and not discounted
    order = term.post("/orders", {"channel": "takeout", "items": [
        {"product_id": m["coffee"]["id"], "variant_id": m["coffee"]["variants"][1]["id"]}]}, status=201)
    r = sell(term, order["id"], 2500)
    code, o = r["code"], r["order"]
    assert len(code.replace(" ", "")) == 16 and r["last4"] == code[-4:]
    line = next(i for i in o["items"] if i["name"] == "Gift card")
    assert line["variant_name"] == f"···{r['last4']}" and line["status"] == "sent"
    assert o["subtotal_cents"] == 325 + 2500 and o["tax_cents"] == 42 and o["total_cents"] == 325 + 42 + 2500
    o = term.post(f"/orders/{order['id']}/discount", {"type": "percent", "value": "10", "reason": "staff",
                                                    "approval": {"pin": "9999"}})
    assert o["discount_cents"] == 33  # 10% of the coffee only
    term.post(f"/orders/{order['id']}/discount/remove", {"approval": {"pin": "9999"}})
    # not usable before the order is paid; a gift card cannot pay for a gift card
    assert check(term, code)["status"] == "unknown"
    assert pay(term, order["id"], status=400, method="gift_card", amount_cents=100,
               gift_card_code=code)["error"]["code"] == "gift_card_for_gift_card"
    # a physical card's number cannot be sold twice
    other = term.post("/orders", {"channel": "takeout", "items": []}, status=201)
    sell(term, other["id"], 1000, code="TBX-0000-1111")
    assert sell(term, order["id"], 1000, code="tbx 0000 1111", status=409)["error"]["code"] == "gift_card_exists"
    assert sell(term, order["id"], 100, status=422)["error"]["code"] == "validation_error"
    # its line voided before payment: cancelled, and the number can be sold again
    o2 = term.get(f"/orders/{other['id']}")
    gl = next(i for i in o2["items"] if i["name"] == "Gift card")
    term.post(f"/orders/{other['id']}/items/{gl['id']}/void", {"reason": "mistake", "approval": {"pin": "9999"}})
    assert check(term, "TBX00001111")["status"] == "unknown"

    # paid: the card is active with its value
    term.post(f"/orders/{order['id']}/send")
    paid = pay(term, order["id"], amount_cents=2867, tendered_cents=3000)["order"]
    assert paid["status"] == "closed"
    assert check(term, code) == {"last4": r["last4"], "status": "active", "balance_cents": 2500}

    # spend it: at most the balance, no tip; reports count the spending as sales, not the sale of the card
    o3 = sent_order(term, m)  # 17.80
    assert pay(term, o3["id"], status=400, method="gift_card", amount_cents=1780, tip_cents=100,
               gift_card_code=code)["error"]["code"] == "tip_not_allowed"
    assert pay(term, o3["id"], status=400, method="gift_card", amount_cents=1780,
               gift_card_code="0000 0000 0000 0000")["error"]["code"] == "gift_card_invalid"
    g = pay(term, o3["id"], method="gift_card", amount_cents=1780, gift_card_code=code.replace(" ", ""))
    assert g["payment"]["state"] == "succeeded" and g["payment"]["card_last4"] == r["last4"]
    assert g["order"]["status"] == "closed"
    assert check(term, code)["balance_cents"] == 720
    o4 = sent_order(term, m)
    err = pay(term, o4["id"], status=400, method="gift_card", amount_cents=1780, gift_card_code=code)
    assert err["error"]["code"] == "gift_card_insufficient" and err["error"]["details"]["balance_cents"] == 720
    # refunding a gift card payment puts it back on the card
    term.post(f"/payments/{g['payment']['id']}/refunds", {"client_refund_id": cid(), "amount_cents": 500,
                                                          "reason": "cold", "approval": {"pin": "9999"}}, status=201)
    assert check(term, code)["balance_cents"] == 1220

    # back office: list, ledger, disable and enable; the sale cannot be refunded while the card is active
    lst = t.get("/gift-cards")
    assert lst["outstanding_cents"] == 1220 and lst["active_count"] == 1 and lst["sold_cents"] == 2500
    assert lst["redeemed_cents"] == 1280
    card = next(c for c in lst["cards"] if c["last4"] == r["last4"])
    detail = t.get(f"/gift-cards/{card['id']}")
    assert [(e["kind"], e["amount_cents"], e["balance_after_cents"]) for e in detail["events"]] == [
        ("activated", 2500, 2500), ("redeemed", -1780, 720), ("refunded", 500, 1220)]
    [sale_payment] = term.get(f"/orders/{order['id']}/payments")
    refund = {"client_refund_id": cid(), "amount_cents": 400, "reason": "returned", "approval": {"pin": "9999"}}
    err = term.post(f"/payments/{sale_payment['id']}/refunds", refund, status=400)
    assert err["error"]["code"] == "gift_card_sold"  # only the coffee's 3.67 could be refunded
    d = t.post(f"/gift-cards/{card['id']}/disable", {"note": "lost"})
    assert d["status"] == "disabled" and d["balance_cents"] == 1220
    assert pay(term, o4["id"], status=400, method="gift_card", amount_cents=100,
               gift_card_code=code)["error"]["code"] == "gift_card_invalid"
    assert t.post(f"/gift-cards/{card['id']}/enable", {})["status"] == "active"

    # reports: the $25 card is not a sale; the $17.80 spent on food is (net of the $5 refund)
    s = report(t, "/analytics/sales")
    tot = cards(s, "totals")
    assert tot["gift_cards_sold"]["value"] == 2500
    assert tot["gross_sales"]["value"] == 325 + 1575

    # other tenants cannot see or use the card
    rival = Tenant(client)
    assert rival.get("/gift-cards")["cards"] == []

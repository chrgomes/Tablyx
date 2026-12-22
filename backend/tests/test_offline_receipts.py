"""Receipts for sales made offline: the QR receipt finds its sale once it uploads, and an email taken at the till is
queued in the customer messages outbox (sent when email is set up, recorded as skipped when it is not)."""
import hashlib
import secrets
import uuid

from sqlalchemy import select, text

from app.core.config import get_settings
from app.models import Notification
from app.models.enums import NotificationStatus
from app.modules.online import notify
from conftest import API, owner_engine
from test_analytics_7c import db_for, smtp  # noqa: F401 - the local SMTP server fixture
from test_offline_cash import _sam, cart, sale, upload  # noqa: F401 - the food cart fixture


def token() -> str:
    return secrets.token_urlsafe(16)  # 128 bits, as the tablet makes it


def email_event(ev, address, tok=None):
    e = {"type": "receipt_email", "id": uuid.uuid4().hex, "order_id": ev["id"], "email": address}
    if tok:
        e["receipt_token"] = tok
    return e


def test_qr_receipt_finds_the_sale_once_it_uploads(cart, client):
    t, m, term, kit = cart["t"], cart["m"], cart["term"], cart["kit"]
    tok = token()
    ev = sale(m, kit, kit["number_start"], emp=_sam(t), receipt_token=tok)
    r = client.get(f"{API}/public/receipts/{tok}")
    assert r.status_code == 404 and r.json()["error"]["code"] == "receipt_not_found"  # not uploaded yet

    assert upload(term, kit["kit_id"], [ev])["results"][0]["status"] == "saved"
    r = client.get(f"{API}/public/receipts/{tok}")  # no sign-in: the code is the key
    assert r.status_code == 200, r.text
    rec = r.json()
    assert rec["business"]["name"] == "Dogs on Queen" and rec["order"]["number"] == kit["number_start"]
    assert [(i["quantity"], i["name"]) for i in rec["items"]] == [(1, "Burger")]
    assert rec["total_cents"] == ev["total_cents"] and rec["payments"][0]["method"] == "cash"
    assert rec["payments"][0]["change_cents"] == ev["payment"]["change_cents"]
    # nothing internal: no ids, staff, card details or table
    assert "id" not in rec["order"] and "employee_id" not in str(rec) and "card_last4" not in str(rec)
    # the order keeps only the code's hash
    with owner_engine.connect() as c:
        h = c.execute(text("SELECT receipt_hash FROM orders WHERE client_order_id = :i"), {"i": ev["id"]}).scalar()
    assert h == hashlib.sha256(tok.encode()).hexdigest() and tok not in h
    assert client.get(f"{API}/public/receipts/{token()}").status_code == 404
    # sales without a code (older tablets) still upload
    plain = sale(m, kit, kit["number_start"] + 1, emp=_sam(t))
    assert upload(term, kit["kit_id"], [plain])["results"][0]["status"] == "saved"


def test_email_receipt_is_sent_after_the_sale_uploads(cart, smtp):  # noqa: F811
    t, m, term, kit = cart["t"], cart["m"], cart["term"], cart["kit"]
    tok = token()
    ev = sale(m, kit, kit["number_start"], qty=2, emp=_sam(t), receipt_token=tok)
    mail = email_event(ev, "Casey@Example.com", tok)
    out = upload(term, kit["kit_id"], [ev, mail])
    assert [r["status"] for r in out["results"]] == ["saved", "saved"]
    assert out["results"][1]["note"] is None
    # sent again (the tablet did not hear back): no second email
    again = upload(term, kit["kit_id"], [ev, mail])
    assert [r["status"] for r in again["results"]] == ["duplicate", "duplicate"]

    with db_for(t) as db:
        n = db.scalar(select(Notification).where(Notification.kind == "receipt"))
        assert n.status == NotificationStatus.QUEUED and n.to_address == "casey@example.com"
        assert notify.send_due(db) == 1
        db.commit()
    (_, rcpt, msg), = smtp.messages
    assert rcpt == ["casey@example.com"]
    assert msg["Subject"] == f"Dogs on Queen: receipt for order #{kit['number_start']}"
    body = msg.get_payload(decode=True).decode()
    assert "2 x Burger  $25.00" in body and f"Total  ${ev['total_cents'] / 100:.2f}" in body
    assert f"Change  ${ev['payment']['change_cents'] / 100:.2f}" in body
    assert f"/r/{tok}" in body  # the same receipt online
    # the owner sees it on the offline tablet screen, which every plan has (the messages log needs online ordering)
    mails = t.get(f"/locations/{t.location_id}/offline")["receipt_emails"]
    assert [(x["to_address"], x["status"], x["order_number"]) for x in mails] == [
        ("casey@example.com", "sent", kit["number_start"])]
    with owner_engine.connect() as c:
        got = c.execute(text("SELECT customer_email FROM orders WHERE client_order_id = :i"), {"i": ev["id"]}).scalar()
    assert got == "casey@example.com"


def test_email_receipt_without_email_set_up_is_recorded_as_skipped(cart, monkeypatch):
    monkeypatch.setattr(get_settings(), "smtp_host", None)
    t, m, term, kit = cart["t"], cart["m"], cart["term"], cart["kit"]
    ev = sale(m, kit, kit["number_start"], emp=_sam(t), receipt_token=token())
    res = upload(term, kit["kit_id"], [ev, email_event(ev, "casey@example.com")])["results"]
    assert res[1]["status"] == "saved" and "not set up" in res[1]["note"]
    with db_for(t) as db:
        n = db.scalar(select(Notification).where(Notification.kind == "receipt"))
        assert n.status == NotificationStatus.SKIPPED and "not configured" in n.error
        assert "View this receipt online" not in n.body  # no code sent with it: no link


def test_email_receipt_needs_its_sale_and_a_real_address(cart):
    t, m, term, kit = cart["t"], cart["m"], cart["term"], cart["kit"]
    ev = sale(m, kit, kit["number_start"], emp=_sam(t))
    # the sale was refused or never sent: the email is refused too (the tablet keeps it with the refused sale)
    res = upload(term, kit["kit_id"], [email_event(ev, "casey@example.com")])["results"][0]
    assert res["status"] == "rejected" and res["code"] == "order_not_found"
    upload(term, kit["kit_id"], [email_event(ev, "not-an-email")], status=422)
    upload(term, kit["kit_id"], [sale(m, kit, kit["number_start"], emp=_sam(t), receipt_token="short")], status=422)

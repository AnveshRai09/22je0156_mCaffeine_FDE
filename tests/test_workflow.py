"""Permission + workflow rules from the brief, tested through the HTTP API
(same as calling with curl/Postman). Runs against a throwaway SQLite DB."""
import os
import tempfile

_db = tempfile.NamedTemporaryFile(suffix=".db", delete=False).name
os.environ["DATABASE_URL"] = f"sqlite:///{_db}"
os.environ["SEED_PASSWORD"] = "test-pass"
os.environ["SESSION_SECRET"] = "test-secret"
os.environ.pop("SUPABASE_URL", None)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

GOOD = {
    "po_number": "PO-T-001", "po_date": "15-11-2026", "vendor_name": "ABC Industries",
    "document_total": "₹1,24,500.00",
    "line_items": [
        {"sku": "MC-001", "description": "Body Wash 200ml", "quantity": "500", "unit_price": "120", "line_total": "60,000.00"},
        {"sku": "MC-014", "description": "Coffee Face Scrub", "quantity": "300", "unit_price": "95", "line_total": "28500"},
        {"sku": "HY-203", "description": "Sunscreen", "quantity": "200", "unit_price": "180.00", "line_total": "INR 36,000"},
    ],
}


def client(user=None):
    c = TestClient(app)
    c.__enter__()  # run lifespan (create tables + seed)
    if user:
        r = c.post("/api/login", json={"username": user, "password": "test-pass"})
        assert r.status_code == 200, r.text
    return c


def new_po(c, number):
    r = c.post("/api/pos", json={**GOOD, "po_number": number})
    assert r.status_code == 201, r.text
    return r.json()["po"]["id"]


def test_no_login_401():
    c = client()
    assert c.get("/api/pos").status_code == 401
    assert c.post("/api/pos/1/approve").status_code == 401
    assert c.post("/api/login", json={"username": "creator1", "password": "nope"}).status_code == 401


def test_full_flow_and_rules():
    c1, c2, ap, lead = client("creator1"), client("creator2"), client("approver1"), client("lead1")

    pid = new_po(c1, "PO-T-001")
    # creator2 can't open / list / edit / submit creator1's PO
    assert c2.get(f"/api/pos/{pid}").status_code == 404
    assert all(p["id"] != pid for p in c2.get("/api/pos").json())
    assert c2.put(f"/api/pos/{pid}", json=GOOD).status_code == 404
    assert c2.post(f"/api/pos/{pid}/submit").status_code == 404
    # approver can't see someone's DRAFT, and can't approve a DRAFT
    assert ap.get(f"/api/pos/{pid}").status_code == 404
    assert ap.post(f"/api/pos/{pid}/approve").status_code == 409
    # creators can't approve
    assert c1.post(f"/api/pos/{pid}/approve").status_code == 403
    assert c2.post(f"/api/pos/{pid}/approve").status_code == 403

    assert c1.post(f"/api/pos/{pid}/submit").status_code == 200
    # locked after submit
    assert c1.put(f"/api/pos/{pid}", json=GOOD).status_code == 409
    # reject needs a reason
    assert ap.post(f"/api/pos/{pid}/reject", json={"reason": "  "}).status_code == 400
    assert ap.post(f"/api/pos/{pid}/reject").status_code == 400
    assert ap.post(f"/api/pos/{pid}/reject", json={"reason": "Rate for MC-014 is wrong"}).status_code == 200
    # creator fixes the same PO and resubmits
    assert c1.put(f"/api/pos/{pid}", json=GOOD).status_code == 200
    assert c1.post(f"/api/pos/{pid}/submit").status_code == 200
    # approve once; second approve refused
    assert ap.post(f"/api/pos/{pid}/approve").status_code == 200
    assert ap.post(f"/api/pos/{pid}/approve").status_code == 409
    assert ap.post(f"/api/pos/{pid}/reject", json={"reason": "x"}).status_code == 409
    # APPROVED is final
    assert c1.put(f"/api/pos/{pid}", json=GOOD).status_code == 409
    assert c1.post(f"/api/pos/{pid}/submit").status_code == 409

    hist = c1.get(f"/api/pos/{pid}").json()["history"]
    assert [h["action"] for h in hist] == ["SUBMIT", "REJECT", "RESUBMIT", "APPROVE"]
    assert hist[1]["remark"] == "Rate for MC-014 is wrong"
    assert all(h["at"] for h in hist)


def test_lead_cannot_approve_own():
    lead, ap = client("lead1"), client("approver1")
    pid = new_po(lead, "PO-T-LEAD")
    assert lead.post(f"/api/pos/{pid}/submit").status_code == 200
    assert lead.post(f"/api/pos/{pid}/approve").status_code == 403
    assert lead.post(f"/api/pos/{pid}/reject", json={"reason": "x"}).status_code == 403
    assert ap.post(f"/api/pos/{pid}/approve").status_code == 200


def test_lead_can_approve_others():
    c2, lead = client("creator2"), client("lead1")
    pid = new_po(c2, "PO-T-C2")
    c2.post(f"/api/pos/{pid}/submit")
    assert lead.get(f"/api/pos/{pid}").status_code == 200
    assert lead.post(f"/api/pos/{pid}/approve").status_code == 200


def test_approver_cannot_create_or_edit():
    ap, c1 = client("approver1"), client("creator1")
    assert ap.post("/api/pos", json={**GOOD, "po_number": "PO-T-AP"}).status_code == 403
    pid = new_po(c1, "PO-T-AP2")
    c1.post(f"/api/pos/{pid}/submit")
    assert ap.put(f"/api/pos/{pid}", json=GOOD).status_code == 403


def test_duplicate_po_number_any_creator():
    c1, c2 = client("creator1"), client("creator2")
    new_po(c1, "PO-T-DUP")
    r = c2.post("/api/pos", json={**GOOD, "po_number": "po-t-dup"})
    assert r.status_code == 409
    assert "already exists" in r.json()["error"]
    assert "creator" not in r.json()["error"].lower()


def test_submit_blocked_when_totals_wrong():
    c1 = client("creator1")
    r = c1.post("/api/pos", json={**GOOD, "po_number": "PO-T-BAD", "document_total": "1,42,500"})
    assert r.status_code == 201
    assert "document_total" in r.json()["checks"]["errors"]
    pid = r.json()["po"]["id"]
    s = c1.post(f"/api/pos/{pid}/submit")
    assert s.status_code == 422
    assert "document_total" in s.json()["error"]["errors"]


def test_health_ok():
    assert client().get("/health").json()["status"] == "ok"

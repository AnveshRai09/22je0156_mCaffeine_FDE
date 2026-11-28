"""Upload flow with the four sample PDFs (storage faked so tests run offline).
Put the sample PDFs in tests/samples/ (sample_1_digital.pdf ... sample_4_garbled.pdf)."""
from pathlib import Path

import pytest

from tests.test_workflow import client  # reuses the temp DB + seeded users

SAMPLES = Path(__file__).parent / "samples"
stored: dict = {}


@pytest.fixture(autouse=True)
def fake_storage(monkeypatch):
    from app.services import storage
    monkeypatch.setattr(storage, "upload_pdf", lambda key, data: stored.__setitem__(key, data))
    monkeypatch.setattr(storage, "delete_pdf", lambda key: stored.pop(key, None))
    monkeypatch.setattr(storage, "signed_url", lambda key: f"https://signed.example/{key}")


def up(c, name):
    p = SAMPLES / name
    if not p.exists():
        pytest.skip(f"{name} not present")
    return c.post("/api/pos/upload", files={"file": (name, p.read_bytes(), "application/pdf")})


def test_samples_end_to_end():
    c1, c2 = client("creator1"), client("creator2")

    r = up(c1, "sample_1_digital.pdf")
    assert r.status_code == 201, r.text
    po = r.json()["po"]
    assert po["po_number"] == "PO-2026-001" and po["po_date"] == "2026-11-15"
    assert po["vendor_name"] == "ABC Industries" and po["document_total"] == "254200.00"
    assert len(po["line_items"]) == 5 and po["extraction_method"] == "text_layer"
    assert "Walnut Shell" in po["line_items"][3]["description"]
    assert po["checks"]["ok"] and po["checks"]["totals_match"]

    r = up(c1, "sample_2_mismatch.pdf")
    assert r.status_code == 201
    assert "document_total" in r.json()["checks"]["errors"]
    pid2 = r.json()["po"]["id"]
    assert c1.post(f"/api/pos/{pid2}/submit").status_code == 422

    n_files = len(stored)
    r = up(c2, "sample_3_resent.pdf")  # same PO number, other creator
    assert r.status_code == 409 and "already exists" in r.json()["error"]
    assert len(stored) == n_files  # nothing stored for the duplicate

    r = up(c1, "sample_4_garbled.pdf")
    assert r.status_code == 201
    po4 = r.json()["po"]
    assert po4["extraction_method"] == "manual" and po4["po_number"] is None
    assert po4["line_items"] == [] and po4["has_pdf"]

    r = c1.get(f"/api/pos/{po4['id']}/pdf", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"].startswith("https://signed.example/")
    assert c2.get(f"/api/pos/{po4['id']}/pdf", follow_redirects=False).status_code == 404


def test_upload_rejects_non_pdf_and_big():
    c1 = client("creator1")
    assert c1.post("/api/pos/upload", files={"file": ("x.pdf", b"hello", "application/pdf")}).status_code == 400
    big = b"%PDF" + b"0" * (5 * 1024 * 1024)
    assert c1.post("/api/pos/upload", files={"file": ("x.pdf", big, "application/pdf")}).status_code == 413
    assert client("approver1").post("/api/pos/upload",
                                    files={"file": ("x.pdf", b"%PDF", "application/pdf")}).status_code == 403

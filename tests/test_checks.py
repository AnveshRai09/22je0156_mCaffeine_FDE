from datetime import date

from app.services.checks import normalise, run_checks
from app.services.dates import parse_date
from app.services.money import format_inr, parse_money


def test_money_formats_same_value():
    vals = ["₹1,24,500.00", "Rs. 124500", "INR 1,24,500", "124,500", "124500", 124500]
    assert {parse_money(v) for v in vals} == {12450000}
    assert parse_money("₹245.50") == 24550
    assert parse_money("abc") is None and parse_money("") is None


def test_format_inr():
    assert format_inr(12450000) == "₹1,24,500.00"
    assert format_inr(25420000) == "₹2,54,200.00"
    assert format_inr(9500) == "₹95.00"


def test_dates():
    for s in ["15-11-2026", "15/11/2026", "15.11.2026", "15 Nov 2026", "2026-11-15"]:
        assert parse_date(s) == date(2026, 11, 15), s
    assert parse_date("31-02-2026") is None


def _check(payload):
    data, errs = normalise(payload)
    return run_checks(data, errs)


def test_line_and_po_maths():
    base = {"po_number": "PO-1", "po_date": "15-11-2026", "vendor_name": "V", "document_total": "1,42,500",
            "line_items": [{"quantity": "500", "unit_price": "120", "line_total": "60000"},
                           {"quantity": "300", "unit_price": "95", "line_total": "28500"},
                           {"quantity": "200", "unit_price": "180", "line_total": "36000"}]}
    r = _check(base)
    assert "document_total" in r["errors"] and not r["totals_match"]
    r = _check({**base, "document_total": "124500.50"})  # within ₹1
    assert r["ok"] and r["totals_match"]
    bad = {**base, "document_total": "124500",
           "line_items": [{"quantity": "500", "unit_price": "120", "line_total": "6000"}]}
    assert "line_items.0.line_total" in _check(bad)["errors"]


def test_required_and_positive():
    r = _check({"line_items": [{"quantity": "-1", "unit_price": "0", "line_total": "0"}]})
    for k in ["po_number", "po_date", "vendor_name", "document_total",
              "line_items.0.quantity", "line_items.0.unit_price"]:
        assert k in r["errors"], k


def test_no_lines_note():
    r = _check({"po_number": "PO-1", "po_date": "15-11-2026", "vendor_name": "V", "document_total": "100"})
    assert r["ok"] and not r["line_items_checked"]
    assert any("Line items not checked" in n for n in r["notes"])

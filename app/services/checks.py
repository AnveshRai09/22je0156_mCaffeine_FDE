"""Server-side PO checks (brief section 5). They run on every save and again on submit,
whatever the browser sent.

Field keys in `errors` match the form's field names so the UI can highlight them:
  po_number, po_date, vendor_name, document_total,
  line_items.<i>.quantity / unit_price / line_total, line_items
Check 5 (duplicates) is enforced by the DB unique constraint, see workflow.save_po().
"""
from app.services.dates import parse_date
from app.services.money import format_inr, parse_money, parse_quantity

TOLERANCE_PAISE = 100  # ₹1


def normalise(payload: dict) -> tuple[dict, dict]:
    """Turn raw form/JSON values into typed values. Returns (data, parse_errors)."""
    errors: dict[str, str] = {}
    data: dict = {}

    data["po_number"] = (str(payload.get("po_number") or "").strip() or None)
    if data["po_number"]:
        data["po_number"] = data["po_number"].upper()
    data["vendor_name"] = (str(payload.get("vendor_name") or "").strip() or None)

    raw_date = payload.get("po_date")
    data["po_date"] = parse_date(raw_date)
    if raw_date not in (None, "") and data["po_date"] is None:
        errors["po_date"] = "Date not understood. Use DD-MM-YYYY."

    raw_total = payload.get("document_total")
    data["document_total_paise"] = parse_money(raw_total)
    if raw_total not in (None, "") and data["document_total_paise"] is None:
        errors["document_total"] = "Not a valid amount."

    items = []
    for i, raw in enumerate(payload.get("line_items") or []):
        if not any(str(raw.get(k) or "").strip() for k in
                   ("sku", "description", "quantity", "unit_price", "line_total")):
            continue  # fully empty row from the form: ignore
        item = {
            "sku": (str(raw.get("sku") or "").strip() or None),
            "description": (str(raw.get("description") or "").strip() or None),
            "quantity": parse_quantity(raw.get("quantity")),
            "unit_price_paise": parse_money(raw.get("unit_price")),
            "line_total_paise": parse_money(raw.get("line_total")),
        }
        idx = len(items)
        if raw.get("quantity") not in (None, "") and item["quantity"] is None:
            errors[f"line_items.{idx}.quantity"] = "Quantity must be a whole number."
        if raw.get("unit_price") not in (None, "") and item["unit_price_paise"] is None:
            errors[f"line_items.{idx}.unit_price"] = "Not a valid amount."
        if raw.get("line_total") not in (None, "") and item["line_total_paise"] is None:
            errors[f"line_items.{idx}.line_total"] = "Not a valid amount."
        items.append(item)
    data["line_items"] = items
    return data, errors


def run_checks(data: dict, parse_errors: dict | None = None) -> dict:
    errors: dict[str, str] = dict(parse_errors or {})
    notes: list[str] = []

    # 1. Required fields
    if not data.get("po_number"):
        errors.setdefault("po_number", "PO number is required.")
    if not data.get("po_date"):
        errors.setdefault("po_date", "PO date is required.")
    if not data.get("vendor_name"):
        errors.setdefault("vendor_name", "Vendor name is required.")
    total = data.get("document_total_paise")
    if total is None:
        errors.setdefault("document_total", "PO total is required.")
    elif total <= 0:
        errors.setdefault("document_total", "PO total must be positive.")

    # 2 + 3. Valid numbers and line maths
    items = data.get("line_items") or []
    calculated = 0
    lines_complete = True
    for i, it in enumerate(items):
        q, up, lt = it.get("quantity"), it.get("unit_price_paise"), it.get("line_total_paise")
        if q is None:
            errors.setdefault(f"line_items.{i}.quantity", "Quantity is required.")
        elif q <= 0:
            errors.setdefault(f"line_items.{i}.quantity", "Quantity must be positive.")
        if up is None:
            errors.setdefault(f"line_items.{i}.unit_price", "Unit price is required.")
        elif up <= 0:
            errors.setdefault(f"line_items.{i}.unit_price", "Unit price must be positive.")
        if lt is None:
            errors.setdefault(f"line_items.{i}.line_total", "Line total is required.")
            lines_complete = False
        else:
            calculated += lt
        if q and up and lt is not None and q > 0 and up > 0:
            expected = q * up
            if abs(expected - lt) > TOLERANCE_PAISE:
                errors.setdefault(
                    f"line_items.{i}.line_total",
                    f"Qty × price = {format_inr(expected)}, but line total says {format_inr(lt)}.",
                )

    # 4. PO maths
    line_items_checked = bool(items)
    if not items:
        notes.append("Line items not checked: this PO has no line items.")
    elif lines_complete and total is not None:
        if abs(calculated - total) > TOLERANCE_PAISE:
            errors.setdefault(
                "document_total",
                f"Line items add up to {format_inr(calculated)}, but the PO total says {format_inr(total)}.",
            )

    return {
        "ok": not errors,
        "errors": errors,
        "notes": notes,
        "line_items_checked": line_items_checked,
        "calculated_total_paise": calculated if items else None,
        "totals_match": (line_items_checked and lines_complete and total is not None
                         and abs(calculated - total) <= TOLERANCE_PAISE),
    }

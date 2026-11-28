"""Read a PO PDF.

1. Pull the text layer with pdfplumber.
2. Decide if that text is *usable*: not just "is there text", but "does it look like
   a PO in readable characters" (sample 4 has plenty of text, all garbage).
3. If usable: parse header (number, date, vendor, total) and line items.
   If not: return method="manual" with empty fields so the form is NOT filled with garbage.

The parser only proposes values. Every value still goes through checks.py, and the
creator reviews and edits before submitting.
"""
import io
import logging
import re
import string

import pdfplumber

from app.services.dates import parse_date
from app.services.money import parse_money, parse_quantity

log = logging.getLogger("po-tool.parser")

MONEY = r"(?:₹|Rs\.?|INR)?\s*\d[\d,]*(?:\.\d{1,2})?"
SKU = r"[A-Z]{2,4}-\d{2,5}"
KEYWORDS = ("purchase", "order", "total", "vendor", "supplier", "qty", "quantity", "amount", "date", "po")
_OK_CHARS = set(string.ascii_letters + string.digits + string.punctuation + "₹–—’‘“”•")


# ---------- is the text usable? ----------

def text_quality(text: str) -> dict:
    chars = [c for c in text if not c.isspace()]
    n = len(chars)
    ok_ratio = (sum(c in _OK_CHARS for c in chars) / n) if n else 0.0
    words = re.findall(r"[A-Za-z]{2,}", text.lower())
    kw_hits = sorted({k for k in KEYWORDS if k in words or (k == "po" and re.search(r"\bp\.?\s?o\b", text.lower()))})
    # vowel-bearing words: real English words have vowels; random runs of capitals rarely do
    vowel_words = [w for w in words if re.search(r"[aeiou]", w)]
    vowel_ratio = len(vowel_words) / len(words) if words else 0.0
    return {"chars": n, "ok_ratio": round(ok_ratio, 3), "keywords": kw_hits,
            "vowel_ratio": round(vowel_ratio, 3)}


def is_usable(q: dict) -> tuple[bool, str]:
    if q["chars"] < 30:
        return False, "This PDF has no text layer (it looks like a scan or photo)."
    if q["ok_ratio"] < 0.85 or len(q["keywords"]) < 2 or q["vowel_ratio"] < 0.5:
        return False, "This PDF's text layer is garbled (unreadable characters)."
    return True, ""


# ---------- header ----------

PO_LABEL = re.compile(
    r"(?:P\.?\s?O\.?\s*(?:Number|No\.?|Num\.?|#)|Purchase\s+Order\s+(?:Number|No\.?|#)|Order\s+(?:Number|No\.?|#))"
    r"\s*[:#.\-]?\s*([A-Z0-9][A-Z0-9/\-]{2,})",
    re.IGNORECASE,
)
DATE_VALUE = r"(\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}|\d{1,2}[\s-]+[A-Za-z]{3,9}[\s,-]+\d{4})"
DATE_LABEL = re.compile(r"(?:P\.?\s?O\.?\s*Date|Order\s+Date|Date)\s*[:.\-]?\s*" + DATE_VALUE, re.IGNORECASE)
VENDOR_LABEL = re.compile(
    r"(?:Vendor|Supplier)(?:\s+Name)?\s*[:\-]\s*(.+?)(?=\s{2,}|\s+(?:Delivery|Payment|PO\s*Date|Order\s+Date|Date|GSTIN)\b|$)",
    re.IGNORECASE | re.MULTILINE,
)
TOTAL_LABEL = re.compile(
    r"(?:PO\s+TOTAL|GRAND\s+TOTAL|TOTAL\s+AMOUNT|NET\s+TOTAL|(?<!SUB\s)(?<!SUB-)\bTOTAL)\s*(?:\(.*?\))?\s*[:\-]?\s*(" + MONEY + r")",
    re.IGNORECASE,
)


def parse_header(text: str) -> dict:
    out = {"po_number": None, "po_date": None, "vendor_name": None, "document_total": None}
    m = PO_LABEL.search(text)
    if m:
        out["po_number"] = m.group(1).strip(" .:-").upper()
    else:
        m = re.search(r"\bPO[-/]\d{4}[-/]\d{2,6}\b", text, re.IGNORECASE)
        if m:
            out["po_number"] = m.group(0).upper()

    m = DATE_LABEL.search(text)
    if m and parse_date(m.group(1).strip()):
        out["po_date"] = parse_date(m.group(1).strip()).isoformat()

    m = VENDOR_LABEL.search(text)
    if m and m.group(1).strip():
        out["vendor_name"] = m.group(1).strip(" :-")
    else:
        # Boxed templates: "SUPPLIER" on its own line, name on the next line.
        m = re.search(r"^\s*(?:SUPPLIER|VENDOR)\b[^\n]*\n\s*(.+)$", text, re.IGNORECASE | re.MULTILINE)
        if m:
            name = re.split(r"\s{2,}|\s+PEP\s+Brands", m.group(1))[0].strip()
            out["vendor_name"] = name or None

    totals = TOTAL_LABEL.findall(text)
    if totals:
        # Prefer the last total on the page (footer), which is the PO total.
        out["document_total"] = totals[-1].strip()
    return out


# ---------- line items ----------

LINE = re.compile(
    r"^\s*(?:\d{1,3}\s+)?(" + SKU + r")\s+(.+?)\s+(\d[\d,]*)\s+(" + MONEY + r")\s+(" + MONEY + r")\s*$"
)
STOP = re.compile(r"\b(?:TOTAL|Amount\s+in\s+words|Terms|Notes?|Authori[sz]ed)\b", re.IGNORECASE)


def parse_lines(text: str) -> list[dict]:
    items: list[dict] = []
    in_table = False
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        m = LINE.match(line)
        if m:
            in_table = True
            items.append({
                "sku": m.group(1),
                "description": m.group(2).strip(),
                "quantity": str(parse_quantity(m.group(3))),
                "unit_price": _plain(m.group(4)),
                "line_total": _plain(m.group(5)),
            })
            continue
        if in_table and STOP.search(line):
            break
        # A description that wrapped: text-only line right after an item row.
        if in_table and items and not re.search(r"\d[\d,]*\.\d{2}", line) and len(line) < 80:
            items[-1]["description"] += " " + line
    return items


def _plain(money_text: str) -> str:
    p = parse_money(money_text)
    if p is None:
        return money_text
    return f"{p // 100}.{p % 100:02d}"


# ---------- entry point ----------

def extract_text(pdf_bytes: bytes) -> str:
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        return "\n".join((page.extract_text() or "") for page in pdf.pages)


def read_po(pdf_bytes: bytes) -> dict:
    """Returns {"method", "note", "fields": {...}|None, "quality": {...}}"""
    try:
        text = extract_text(pdf_bytes)
    except Exception as exc:  # noqa: BLE001 — broken/encrypted PDFs
        log.warning("pdfplumber failed: %s", exc)
        return {"method": "manual", "note": "This PDF couldn't be opened for reading. Please enter the details by hand.",
                "fields": None, "quality": None}
    q = text_quality(text)
    usable, why = is_usable(q)
    log.info("PDF text quality %s usable=%s", q, usable)
    if not usable:
        return {"method": "manual", "note": why + " It can't be read automatically — please enter the details by hand.",
                "fields": None, "quality": q}

    fields = parse_header(text)
    fields["line_items"] = parse_lines(text)
    found = [k for k in ("po_number", "po_date", "vendor_name", "document_total") if fields.get(k)]
    note = f"Found {len(found)}/4 header fields and {len(fields['line_items'])} line items. Please review before submitting."
    return {"method": "text_layer", "note": note, "fields": fields, "quality": q}

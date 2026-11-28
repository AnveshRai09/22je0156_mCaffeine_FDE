"""Date parsing. Day-month-year is assumed (Indian POs).

Accepts 15-11-2026, 15/11/2026, 15.11.2026, 15 Nov 2026, 15-Nov-2026, and ISO 2026-11-15.
"""
import re
from datetime import date

_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}


def parse_date(value) -> date | None:
    if value is None:
        return None
    if isinstance(value, date):
        return value
    s = str(value).strip()
    if not s:
        return None
    try:
        m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)  # ISO from the date input
        if m:
            return date(int(m[1]), int(m[2]), int(m[3]))
        m = re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})", s)
        if m:
            y = int(m[3])
            y = y + 2000 if y < 100 else y
            return date(y, int(m[2]), int(m[1]))
        m = re.fullmatch(r"(\d{1,2})[\s-]+([A-Za-z]{3,9})[\s,-]+(\d{4})", s)
        if m and m[2][:3].lower() in _MONTHS:
            return date(int(m[3]), _MONTHS[m[2][:3].lower()], int(m[1]))
    except ValueError:  # e.g. 31-02-2026
        return None
    return None


def show_date(d: date | None) -> str:
    return d.strftime("%d-%m-%Y") if d else ""

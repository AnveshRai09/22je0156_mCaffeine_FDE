"""Money parsing. Everything becomes integer paise; floats never touch money.

₹1,24,500.00 / Rs. 124500 / INR 1,24,500 / 124,500 / 124500.5 -> same kind of value.
"""
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

_STRIP = re.compile(r"(₹|rs\.?|inr|\s|,)", re.IGNORECASE)


def parse_money(value) -> int | None:
    """Return paise as int, or None if the value is empty / not a number."""
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value * 100
    if isinstance(value, float):
        # JSON numbers arrive as float; go through str() to avoid binary noise.
        value = repr(value)
    s = _STRIP.sub("", str(value))
    if s in ("", "-", "."):
        return None
    try:
        d = Decimal(s)
    except InvalidOperation:
        return None
    if not d.is_finite():
        return None
    return int((d * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def parse_quantity(value) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    s = re.sub(r"[,\s]", "", str(value))
    if s == "":
        return None
    try:
        d = Decimal(s)
    except InvalidOperation:
        return None
    if not d.is_finite() or d != d.to_integral_value():
        return None
    return int(d)


def format_inr(paise: int | None) -> str:
    """Indian grouping: 12345600 paise -> ₹1,23,456.00"""
    if paise is None:
        return ""
    neg = paise < 0
    paise = abs(paise)
    rupees, p = divmod(paise, 100)
    s = str(rupees)
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        s = ",".join(groups) + "," + tail
    return f"{'-' if neg else ''}₹{s}.{p:02d}"


def paise_to_str(paise: int | None) -> str:
    """Plain decimal string for form inputs: 12345600 -> '123456.00'."""
    if paise is None:
        return ""
    sign = "-" if paise < 0 else ""
    r, p = divmod(abs(paise), 100)
    return f"{sign}{r}.{p:02d}"

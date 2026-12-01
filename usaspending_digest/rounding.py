"""Dollar amounts in the email (2026-11-30 rule for every Federal Data Stories newsletter): under $10 million one
decimal ($4.7 million, $5 million), $10 million to under $1 billion whole millions ($136 million from $135.6M),
$1 billion and up billions with one decimal, ".0" dropped ($2.2 billion, $1.5 billion from $1.53B, $40 billion;
2026-12-01). Half-up on the decimal value, so $9.95M -> $10 million, $999.5M -> $1 billion, $1.05B ->
$1.1 billion (float round() would give 1.0). Amounts under $1 million keep render.money's own format."""
from decimal import ROUND_HALF_UP, Decimal


def _q(d: Decimal, places: int) -> Decimal:
    return d.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


def _s(d: Decimal) -> str:
    s = f"{d:f}"
    return s.rstrip("0").rstrip(".") if "." in s else s


def round_money_parts(x: float) -> tuple[str, str, str]:
    """(sign, number, unit) with unit 'M' or 'B', for |x| >= 1e6. E.g. 135.6e6 -> ('', '136', 'M')."""
    sign = "-" if x < 0 else ""
    a = abs(Decimal(repr(float(x))))
    m1 = _q(a / Decimal(10**6), 1)
    if m1 < 10:
        return sign, _s(m1), "M"
    m0 = _q(a / Decimal(10**6), 0)
    if m0 < 1000:
        return sign, _s(m0), "M"
    return sign, _s(_q(a / Decimal(10**9), 1)), "B"

"""Dollar rounding for the newsletter (2026-11-30): amounts of $10 million or more are rounded to the nearest million.

Rule (absolute value a, sign kept):
  a < 9.95M (one-decimal rounding stays under 10.0) -> millions, one decimal, ".0" dropped: $4.7M, $5M, $9.9M
  otherwise, if whole-million rounding < 1000     -> whole millions: $10M (9.95M..10.49M), $136M (135.6M), $999M
  otherwise                                         -> billions, one decimal, ".0" dropped (2026-12-01):
                                                       $999.6M -> $1 billion, $1.05B -> $1.1 billion, $264.8 billion,
                                                       $40 billion
Half-up rounding on the decimal value (Decimal(repr(x))), not float round() (banker's/float error: 1.05 -> 1.0).
Amounts under $1M are not covered: render.money keeps "$123,456".
"""
from decimal import Decimal, ROUND_HALF_UP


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


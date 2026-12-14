from decimal import ROUND_HALF_UP, Decimal, InvalidOperation


MAX_EUROS = 1_000_000  # biggest amount any input takes; keeps cents well inside SQLite's INTEGER


def to_cents(euros):
    """Euros as typed (float or text) to whole cents, rounding half up. Raises ValueError past MAX_EUROS."""
    try:
        value = Decimal(str(euros))
    except InvalidOperation:
        raise ValueError(f"not a number: {euros!r}") from None
    if not value.is_finite() or abs(value) > MAX_EUROS:
        raise ValueError(f"amount out of range: {euros!r}")
    return int((value * 100).quantize(Decimal(1), ROUND_HALF_UP))


def to_bps(percent):
    """A fee percentage to basis points: 12.8 -> 1280."""
    return to_cents(percent)


def net_profit(sale_cents, cost_cents, fee_bps, fee_fixed_cents=0, shipping_cents=0):
    """All amounts in cents. Return (platform fee, net profit, margin % of the sale price)."""
    fee = (sale_cents * fee_bps + 5_000) // 10_000 + fee_fixed_cents  # rounded half up to the cent
    net = sale_cents - fee - cost_cents - shipping_cents
    margin = Decimal(net * 100) / sale_cents if sale_cents else Decimal(0)
    return fee, net, margin.quantize(Decimal("0.1"), ROUND_HALF_UP)


def sale_profit_cents(sold):
    """What one sold listing left, in cents. A returned parcel only loses the shipping out; its fee is not counted."""
    if sold["status"] == "returned":
        return -sold["shipping_cents"]
    return sold["sale_cents"] - sold["sale_fee_cents"] - sold["cost_cents"] - sold["shipping_cents"]


def lowest_sale(cost_cents, fee_bps, fee_fixed_cents=0, shipping_cents=0, min_profit_cents=0, min_margin_bps=0):
    """Smallest sale price, in cents, that still keeps min_profit_cents and a margin of min_margin_bps
    (20% is 2000) of the sale price. None if no price up to MAX_EUROS does."""

    def enough(sale):
        net = net_profit(sale, cost_cents, fee_bps, fee_fixed_cents, shipping_cents)[1]
        return net >= min_profit_cents and net * 10_000 >= min_margin_bps * sale

    low, high = 1, MAX_EUROS * 100
    if not enough(high):
        return None
    while low < high:  # the profit only rises with the price, give or take a cent of fee rounding
        middle = (low + high) // 2
        if enough(middle):
            high = middle
        else:
            low = middle + 1
    return next(sale for sale in range(max(1, high - 5), high + 1) if enough(sale))

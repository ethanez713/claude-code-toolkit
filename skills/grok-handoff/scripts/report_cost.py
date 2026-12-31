"""Dollar cost of Claude assistant messages."""

from report_io import _num

def message_cost(usage, model, prices):
    """Dollar cost of one assistant message.

    Cache writes come from ``cache_creation.ephemeral_5m/1h_input_tokens``.
    The flat ``cache_creation_input_tokens`` total mixes the two TTLs, which
    are priced at different multiples, so it is not a bucket of its own.
    A model id with no row (including ``<synthetic>``) costs 0.
    """
    if not isinstance(usage, dict) or not model:
        return 0.0
    price = (prices.get("models") or {}).get(model)
    if not price or "in" not in price or "out" not in price:
        return 0.0
    mult = prices.get("multipliers") or {}
    write_5m = float(mult.get("cache_write_5m", 1.25))
    write_1h = float(mult.get("cache_write_1h", 2.0))
    if "cache_read" in price:
        read_mult = float(price["cache_read"])
    else:
        read_mult = float(mult.get("cache_read", 0.1))
    created = usage.get("cache_creation") if isinstance(usage.get("cache_creation"), dict) else {}
    rate_in = float(price["in"])
    return (
        _num(usage, "input_tokens") * rate_in
        + _num(usage, "output_tokens") * float(price["out"])
        + _num(created, "ephemeral_5m_input_tokens") * rate_in * write_5m
        + _num(created, "ephemeral_1h_input_tokens") * rate_in * write_1h
        + _num(usage, "cache_read_input_tokens") * rate_in * read_mult
    )

def is_unpriced(model, prices):
    return bool(model) and model != "<synthetic>" and model not in (prices.get("models") or {})


def unpriced_line(unpriced):
    """Turns of a model with no price row cost $0, which silently shrinks both overhead and baseline."""
    if not unpriced:
        return None
    models = ", ".join(f"{model} x{count}" for model, count in sorted(unpriced.items()))
    return f"UNPRICED {models}: add to prices.json and drop the $0 rows from claude_side/baseline before reading verdicts"

"""EMA crossover strategy logic (pure functions, easy to unit-test)."""


def ema(values, period):
    """Exponential moving average, seeded with the SMA of the first `period` values.

    Returns a list aligned with `values`; entries before the seed are None.
    """
    if period < 1:
        raise ValueError("period must be >= 1")
    if len(values) < period:
        raise ValueError(f"need at least {period} values, got {len(values)}")

    k = 2.0 / (period + 1)
    result = [None] * (period - 1)
    seed = sum(values[:period]) / period
    current = seed
    result.append(seed)
    for value in values[period:]:
        current = value * k + current * (1 - k)
        result.append(current)
    return result


def signal(closes, ema_values, in_position):
    """State-based decision on the latest closed candle.

    Buy when price is above its EMA, sell (close long) when it is below.
    Returns 'open_long', 'close_long' or 'hold'.
    """
    if not closes or not ema_values:
        return "hold"
    price = closes[-1]
    avg = ema_values[-1]
    if avg is None:
        return "hold"
    if not in_position and price > avg:
        return "open_long"
    if in_position and price < avg:
        return "close_long"
    return "hold"


def target_position(closes, ema_values, allow_short=True):
    """Desired position after the latest closed candle: 'long', 'short' or 'flat'.

    'hold' means no action (not enough data, or price exactly on the EMA).
    """
    if not closes or not ema_values or ema_values[-1] is None:
        return "hold"
    if closes[-1] > ema_values[-1]:
        return "long"
    if closes[-1] < ema_values[-1]:
        return "short" if allow_short else "flat"
    return "hold"

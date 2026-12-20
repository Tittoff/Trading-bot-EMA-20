"""Backtest of the EMA-20 crossover strategy on OKX perpetual swaps.

Rules mirror bot.py exactly:
- long when the last closed candle's close is above its EMA(20)
- flat when it is below
- orders executed at the next candle's open (the bot acts after the close)
- taker fee applied on notional at each entry and exit

Usage: python backtest.py [inst_id] [bar] [ema_period]
"""

import math
import sys
from datetime import datetime, timezone

from okx_client import OkxClient
from strategy import ema

TAKER_FEE = 0.0005


def fetch_history(client, inst_id, bar, target=3000, limit=100):
    """Fetch up to `target` candles, oldest first, via paginated history-candles."""
    rows = client.get_candles(inst_id, bar=bar, limit=limit)
    all_rows = list(rows)
    while len(all_rows) < target:
        oldest_ts = all_rows[-1][0]
        more = client._request(
            "GET",
            "/api/v5/market/history-candles",
            params={"instId": inst_id, "bar": bar, "limit": str(limit), "after": oldest_ts},
            auth=False,
        )
        if not more:
            break
        all_rows.extend(more)
    confirmed = [r for r in all_rows if r[8] == "1"]
    confirmed = sorted({r[0]: r for r in confirmed}.values(), key=lambda r: r[0])
    return [
        {
            "ts": int(r[0]),
            "open": float(r[1]),
            "high": float(r[2]),
            "low": float(r[3]),
            "close": float(r[4]),
        }
        for r in confirmed
    ]


def run_backtest(candles, ema_period, fee=TAKER_FEE):
    closes = [c["close"] for c in candles]
    avgs = ema(closes, ema_period)
    warmup = ema_period
    n = len(candles)

    entry_days = set()
    exit_days = set()
    in_position = False
    entry_idx = None
    open_trade = None
    trades = []

    for i in range(warmup, n):
        if not in_position and closes[i] > avgs[i]:
            if i + 1 < n:
                in_position = True
                entry_idx = i + 1
                entry_days.add(i + 1)
        elif in_position and closes[i] < avgs[i]:
            if i + 1 < n:
                exit_days.add(i + 1)
                trades.append((entry_idx, i + 1))
                in_position = False
                entry_idx = None
    if in_position and entry_idx is not None:
        open_trade = (entry_idx, None)

    equity = 1.0
    peak = 1.0
    max_drawdown = 0.0
    pos = False
    days_in_market = 0

    for i in range(warmup, n):
        r = 1.0
        if pos:
            days_in_market += 1
            if i in exit_days:
                r = candles[i]["open"] / closes[i - 1] * (1 - fee)
                pos = False
            else:
                r = closes[i] / closes[i - 1]
        if not pos and i in entry_days:
            r *= closes[i] / candles[i]["open"] * (1 - fee)
            pos = True
        equity *= r
        peak = max(peak, equity)
        max_drawdown = min(max_drawdown, equity / peak - 1)

    if open_trade and pos:
        equity *= 1 - fee

    trade_returns = []
    for entry, exit_idx in trades:
        ret = candles[exit_idx]["open"] / candles[entry]["open"] - 1
        trade_returns.append(ret * (1 - fee) ** 2)
    if open_trade:
        ret = closes[-1] / candles[open_trade[0]]["open"] - 1
        trade_returns.append(ret * (1 - fee) ** 2)

    return {
        "trades": trade_returns,
        "final_equity": equity,
        "max_drawdown": max_drawdown,
        "days_in_market": days_in_market,
        "n_days": n - warmup,
    }


def run_backtest_flip(candles, ema_period, fee=TAKER_FEE):
    """Long when close > EMA, short when close < EMA: flip on every cross."""
    closes = [c["close"] for c in candles]
    avgs = ema(closes, ema_period)
    warmup = ema_period
    n = len(candles)

    equity = 1.0
    peak = 1.0
    max_drawdown = 0.0
    pos = 0
    entry_idx = None
    entry_price = None
    days_in_market = 0
    trade_returns = []
    n_trades = 0

    def close_trade(exit_price):
        nonlocal pos, entry_idx, entry_price, n_trades
        raw = (exit_price / entry_price - 1) if pos == 1 else (entry_price / exit_price - 1)
        trade_returns.append(raw * (1 - fee) ** 2)
        n_trades += 1
        pos = 0
        entry_idx = None
        entry_price = None

    for j in range(warmup, n):
        target = 1 if closes[j - 1] > avgs[j - 1] else -1
        r = 1.0
        if pos != 0:
            days_in_market += 1
            if target != pos:
                r = (1 - fee) * (
                    candles[j]["open"] / closes[j - 1]
                    if pos == 1
                    else closes[j - 1] / candles[j]["open"]
                )
                close_trade(candles[j]["open"])
            else:
                r = closes[j] / closes[j - 1] if pos == 1 else closes[j - 1] / closes[j]
        if pos == 0:
            r *= (closes[j] / candles[j]["open"] if target == 1 else candles[j]["open"] / closes[j]) * (1 - fee)
            pos = target
            entry_idx = j
            entry_price = candles[j]["open"]
        equity *= r
        peak = max(peak, equity)
        max_drawdown = min(max_drawdown, equity / peak - 1)

    if pos != 0:
        close_trade(closes[-1])
        equity *= 1 - fee

    return {
        "trades": trade_returns,
        "final_equity": equity,
        "max_drawdown": max_drawdown,
        "days_in_market": days_in_market,
        "n_days": n - warmup,
    }


def dual_states(candles, entry_period, exit_period, allow_short):
    """Target position after each closed candle: enter on the slow EMA cross,
    exit on the fast EMA cross (hysteresis in between)."""
    closes = [c["close"] for c in candles]
    ema_entry = ema(closes, entry_period)
    ema_exit = ema(closes, exit_period)
    warmup = max(entry_period, exit_period)
    n = len(candles)
    state = [0] * n
    cur = 0
    for i in range(warmup, n):
        cross_up = closes[i] > ema_entry[i] and closes[i - 1] <= ema_entry[i - 1]
        cross_dn = closes[i] < ema_entry[i] and closes[i - 1] >= ema_entry[i - 1]
        if cur == 1:
            if closes[i] < ema_exit[i]:
                cur = -1 if (allow_short and cross_dn) else 0
        elif cur == -1:
            if closes[i] > ema_exit[i]:
                cur = 1 if cross_up else 0
        else:
            if cross_up:
                cur = 1
            elif allow_short and cross_dn:
                cur = -1
        state[i] = cur
    return state, warmup


def run_backtest_dual(candles, entry_period, exit_period, allow_short, fee=TAKER_FEE):
    state, warmup = dual_states(candles, entry_period, exit_period, allow_short)
    n = len(candles)

    equity = 1.0
    peak = 1.0
    max_drawdown = 0.0
    pos = 0
    entry_price = None
    days_in_market = 0
    trade_returns = []

    def close_trade(exit_price):
        nonlocal pos, entry_price
        raw = (exit_price / entry_price - 1) if pos == 1 else (entry_price / exit_price - 1)
        trade_returns.append(raw * (1 - fee) ** 2)
        pos = 0
        entry_price = None

    for j in range(warmup, n):
        target = state[j - 1] if j - 1 >= warmup else 0
        r = 1.0
        if pos != 0:
            days_in_market += 1
            if target != pos:
                r = (1 - fee) * (
                    candles[j]["open"] / candles[j - 1]["close"]
                    if pos == 1
                    else candles[j - 1]["close"] / candles[j]["open"]
                )
                close_trade(candles[j]["open"])
            else:
                r = (
                    candles[j]["close"] / candles[j - 1]["close"]
                    if pos == 1
                    else candles[j - 1]["close"] / candles[j]["close"]
                )
        if pos == 0 and target != 0:
            r *= (
                candles[j]["close"] / candles[j]["open"]
                if target == 1
                else candles[j]["open"] / candles[j]["close"]
            ) * (1 - fee)
            pos = target
            entry_price = candles[j]["open"]
        equity *= r
        peak = max(peak, equity)
        max_drawdown = min(max_drawdown, equity / peak - 1)

    if pos != 0:
        close_trade(candles[-1]["close"])
        equity *= 1 - fee

    return {
        "trades": trade_returns,
        "final_equity": equity,
        "max_drawdown": max_drawdown,
        "days_in_market": days_in_market,
        "n_days": n - warmup,
    }


def run_compounded(candles, ema_period, allow_short, leverage, margin_frac,
                   fee=TAKER_FEE, mm=0.005):
    """Compounded equity, position sized as margin_frac x leverage of the *current*
    equity, isolated margin with simulated liquidations (intraday low/high + gaps).
    This mirrors the live bot sizing. Returns the same dict as run_backtest."""
    closes = [c["close"] for c in candles]
    avgs = ema(closes, ema_period)
    warmup, n = ema_period, len(candles)
    tgt = {}
    cur = 0
    for i in range(warmup, n):
        if closes[i] > avgs[i]:
            cur = 1
        elif closes[i] < avgs[i]:
            cur = -1 if allow_short else 0
        tgt[i] = cur

    equity, peak, max_dd = 1.0, 1.0, 0.0
    pos, entry, liq_price, cum = 0, None, None, 1.0
    liqs = 0
    days_in_market = 0

    def liquidate():
        nonlocal pos, equity, liqs
        equity *= (1 - margin_frac * (1 - mm)) / cum
        pos = 0
        liqs += 1

    for j in range(warmup + 1, n):
        o, h, l, c = candles[j]["open"], candles[j]["high"], candles[j]["low"], candles[j]["close"]
        pc = candles[j - 1]["close"]
        if pos == 1 and o <= liq_price:
            liquidate()
        elif pos == -1 and o >= liq_price:
            liquidate()

        t = tgt.get(j - 1, 0)
        if pos != 0 and t != pos:
            f = (o / pc) if pos == 1 else (pc / o)
            equity *= f * (1 - fee)
            cum *= f
            pos = 0
        if pos == 0 and t != 0:
            equity *= 1 - fee
            pos, entry, cum = t, o, 1.0
            liq_price = entry * (1 - 1 / leverage + mm) if t == 1 else entry * (1 + 1 / leverage - mm)

        if pos == 1 and l <= liq_price:
            liquidate()
        elif pos == -1 and h >= liq_price:
            liquidate()

        if pos != 0:
            days_in_market += 1
            if cum == 1.0:
                f = (c / o) if pos == 1 else (o / c)
            else:
                f = (c / pc) if pos == 1 else (pc / c)
            equity *= f
            cum *= f
        peak = max(peak, equity)
        max_dd = min(max_dd, equity / peak - 1)

    return {
        "trades": [],
        "final_equity": equity,
        "max_drawdown": max_dd,
        "days_in_market": days_in_market,
        "n_days": n - warmup,
        "liquidations": liqs,
    }


def summarize(label, result, candles, ema_period):
    n = result["n_days"]
    years = n / 365.25
    final = result["final_equity"]
    trades = result["trades"]
    wins = [t for t in trades if t > 0]
    losses = [t for t in trades if t <= 0]
    buy_hold = candles[-1]["close"] / candles[ema_period]["open"] - 1
    cagr = (final ** (1 / years) - 1) if years > 0 else 0.0
    first = datetime.fromtimestamp(candles[ema_period]["ts"] / 1000, tz=timezone.utc)
    last = datetime.fromtimestamp(candles[-1]["ts"] / 1000, tz=timezone.utc)

    print(f"\n=== {label} ===")
    print(f"Période testée      : {first:%Y-%m-%d} -> {last:%Y-%m-%d} ({n} jours clôturés)")
    print(f"Equity finale       : {final:.3f}x  ({(final - 1) * 100:+.1f} %) | CAGR {cagr * 100:+.1f} %/an")
    print(f"Buy & hold          : {(buy_hold) * 100:+.1f} %")
    print(f"Nb trades           : {len(trades)}  | jours en position : {result['days_in_market']} ({result['days_in_market'] / n * 100:.0f} %)")
    if trades:
        win_rate = len(wins) / len(trades) * 100
        avg_win = sum(wins) / len(wins) * 100 if wins else 0.0
        avg_loss = sum(losses) / len(losses) * 100 if losses else 0.0
        best = max(trades) * 100
        worst = min(trades) * 100
        print(f"Taux de réussite    : {win_rate:.0f} %  | gain moyen {avg_win:+.1f} % | perte moyenne {avg_loss:+.1f} %")
        print(f"Meilleur/pire trade : {best:+.1f} % / {worst:+.1f} %")
    print(f"Drawdown max        : {result['max_drawdown'] * 100:.1f} %")
    if result.get("liquidations"):
        print(f"Liquidations        : {result['liquidations']} (perte = marge isolée engagée)")


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--compound")]
    compound = None
    for a in sys.argv[1:]:
        if a.startswith("--compound="):
            lev, margin = a.split("=", 1)[1].split(",")
            compound = (float(lev), float(margin))
    inst_id = args[0] if args else "BTC-USDT-SWAP"
    bar = args[1] if len(args) > 1 else "1D"
    entry_period = int(args[2]) if len(args) > 2 else 20
    exit_period = int(args[3]) if len(args) > 3 else entry_period

    client = OkxClient(None, None, None)
    candles = fetch_history(client, inst_id, bar)
    print(f"{len(candles)} bougies {bar} récupérées pour {inst_id}")
    if compound:
        lev, margin_frac = compound
        for allow_short, label in ((False, "long only"), (True, "long & short")):
            summarize(
                f"{inst_id} | EMA {entry_period} | {label} | COMPOSE "
                f"levier {lev:g}x, marge {margin_frac * 100:g} % | frais taker 0,05 %/side",
                run_compounded(candles, entry_period, allow_short, lev, margin_frac),
                candles,
                entry_period,
            )
        return
    if exit_period == entry_period:
        summarize(
            f"{inst_id} | EMA {entry_period} | long only | frais taker 0,05 %/side",
            run_backtest(candles, entry_period),
            candles,
            entry_period,
        )
        summarize(
            f"{inst_id} | EMA {entry_period} | long & short (flip) | frais taker 0,05 %/side",
            run_backtest_flip(candles, entry_period),
            candles,
            entry_period,
        )
    else:
        for allow_short, label in ((False, "long only"), (True, "long & short")):
            summarize(
                f"{inst_id} | entrée EMA {entry_period} / sortie EMA {exit_period} | {label} | frais taker 0,05 %/side",
                run_backtest_dual(candles, entry_period, exit_period, allow_short),
                candles,
                max(entry_period, exit_period),
            )


if __name__ == "__main__":
    main()

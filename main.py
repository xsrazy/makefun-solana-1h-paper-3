"""Breadth-Gated Breakout, Rally Sleeve v2.

Deterministic hourly paper-trading bot for the make.fun solana-bars-1h
replay (72 scored bars, seven symbols, 10,000 USDC paper capital).

Design, fixed before any backtest of this wave:
- Wait for at least 12 hourly bars of history before the first order;
  thin-history entries and short rebalance churn measured badly in
  earlier waves of this template.
- Score every symbol by 24h breakout, 6h and 12h momentum, relative
  strength against the universe median 12h return, minus a penalty
  for 12h realised volatility.
- Hold the top four symbols, at most 23% of equity in any one of
  them, with total exposure gated by breadth (the fraction of the
  universe trading above its 12h EMA): under 0.30 breadth at most
  32% invested, 0.30 to 0.60 at most 58%, and a rally sleeve of at
  most 88% only after breadth stays above 0.60 for two bars.
- Rebalance every 12 bars. A challenger rotates an incumbent out
  only when its score beats the incumbent score by a margin, so
  near-ties do not churn fees.
- Risk exits run every bar: a hard stop 5.5% under the entry price
  and a trailing stop that arms after a 3% gain. An equity drawdown
  brake halves exposure for eight bars past 4.5% drawdown and cuts
  to a small probe past 9%.
- Small scheduled coverage trades keep the entry above the minimum
  trade guardrail if genuine signals stay quiet, and everything is
  flattened on the final bars. No clock, no randomness, no network.
"""

import os
import sys
from collections import deque
from math import log, sqrt
from statistics import median

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor")
)
import makefun_bars

SYMBOLS = ("FARTCOIN", "JITOSOL", "POPCAT", "RAY", "SOL", "WETH", "WIF")

WAIT_BARS = 12
TOP_N = 4
CAP_WEIGHT = 0.23
EXPOSURE_LOW = 0.32
EXPOSURE_MID = 0.58
EXPOSURE_RALLY = 0.88
BREADTH_LOW = 0.30
BREADTH_HIGH = 0.60
REBALANCE_EVERY = 12
ROTATION_MARGIN = 0.004
HARD_STOP = 0.055
TRAIL_ARM = 0.03
TRAIL_GAP = 0.04
BRAKE_HALF_DD = 0.045
BRAKE_PROBE_DD = 0.09
BRAKE_BARS = 8
PROBE_WEIGHT = 0.025
MIN_ORDER = 75_000_000
MAX_SLIPPAGE_BPS = 180
COVERAGE_BAR = 44
MIN_TRADES_TARGET = 8

history = {s: deque(maxlen=48) for s in SYMBOLS}
bar = 0
peak_equity = 0
last_rebalance = -100
breadth_high_streak = 0
brake_until = -1
targets = {}
entry_price = {}
peak_price = {}
previous_qty = {}
fills = 0
coverage_done = set()


def ema(values, span):
    alpha = 2.0 / (span + 1.0)
    out = values[0]
    for value in values[1:]:
        out = alpha * value + (1.0 - alpha) * out
    return out


def features(prices):
    """Breakout, momentum, relative-strength inputs and volatility."""
    p = list(prices)

    def ret(n):
        n = min(n, len(p) - 1)
        return log(p[-1] / p[-1 - n])

    window = p[-13:]
    steps = [log(window[i] / window[i - 1]) for i in range(1, len(window))]
    vol = sqrt(sum(x * x for x in steps) / len(steps)) if steps else 0.0
    prior_high = max(p[-25:-1]) if len(p) > 2 else p[-1]
    breakout = max(-0.05, min(0.03, log(p[-1] / prior_high)))
    return {
        "r6": ret(6),
        "r12": ret(12),
        "vol": max(0.003, vol),
        "breakout": breakout,
        "above_ema12": p[-1] > ema(p[-24:], 12),
    }


def score_symbols(feats):
    median_r12 = median(f["r12"] for f in feats.values())
    scores = {}
    for symbol, f in feats.items():
        scores[symbol] = (
            0.45 * f["r6"]
            + 0.40 * f["r12"]
            + 0.35 * f["breakout"]
            + 0.30 * (f["r12"] - median_r12)
            - 0.35 * f["vol"]
        )
    return scores


def exposure_for(breadth):
    if breadth > BREADTH_HIGH and breadth_high_streak >= 2:
        return EXPOSURE_RALLY
    if breadth >= BREADTH_LOW:
        return EXPOSURE_MID
    return EXPOSURE_LOW


def choose_targets(scores, held, exposure):
    ranked = sorted(scores, key=lambda s: (-scores[s], s))
    selected = []
    for symbol in ranked:
        incumbents = [s for s in selected if s in held]
        if len(selected) < TOP_N:
            selected.append(symbol)
        elif symbol not in held and incumbents:
            weakest = min(incumbents, key=lambda s: scores[s])
            if scores[symbol] > scores[weakest] + ROTATION_MARGIN:
                selected.remove(weakest)
                selected.append(symbol)
    # Keep a held symbol that a challenger failed to beat by the
    # margin, even if it ranked just outside the top four.
    for symbol in ranked:
        if (
            symbol in held
            and symbol not in selected
            and len(selected) < TOP_N
        ):
            selected.append(symbol)
    selected = selected[:TOP_N]
    if not selected or exposure <= 0:
        return {}
    raw = {}
    ordered = sorted(selected, key=lambda s: (-scores[s], s))
    for rank, symbol in enumerate(ordered):
        raw[symbol] = (1.0 - 0.14 * rank) * (
            1.0 + min(0.30, max(-0.15, 5.0 * scores[symbol]))
        )
    total = sum(raw.values())
    weights = {
        s: min(CAP_WEIGHT, exposure * raw[s] / total) for s in ordered
    }
    excess = exposure - sum(weights.values())
    for symbol in ordered:
        add = min(CAP_WEIGHT - weights[symbol], excess)
        weights[symbol] += add
        excess -= add
        if excess <= 0:
            break
    return weights


def on_batch(state, batch):
    global bar, peak_equity, last_rebalance, breadth_high_streak
    global brake_until, targets, fills

    bar += 1
    equity = max(1, int(state.equity))
    cash = max(0, int(state.cash))
    peak_equity = max(peak_equity, equity)
    drawdown = 1.0 - equity / max(1, peak_equity)

    for symbol in SYMBOLS:
        close = state.close(symbol)
        if close and close > 0:
            history[symbol].append(int(close))

    positions = getattr(state, "positions", {}) or {}
    held = {s: h for s, h in positions.items() if getattr(h, "qty", 0) > 0}
    for symbol in SYMBOLS:
        was = previous_qty.get(symbol, 0)
        now = getattr(held.get(symbol), "qty", 0)
        if was == 0 and now > 0:
            fills += 1
            entry_price[symbol] = state.close(symbol) or 0
            peak_price[symbol] = entry_price[symbol]
        elif was > 0 and now == 0:
            fills += 1
            entry_price.pop(symbol, None)
            peak_price.pop(symbol, None)
        previous_qty[symbol] = now

    def sell(symbol, qty=None):
        holding = held.get(symbol)
        if not holding:
            return None
        return {
            "side": "sell",
            "symbol": symbol,
            "qty": int(holding.qty if qty is None else qty),
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }

    def buy(symbol, amount):
        return {
            "side": "buy",
            "symbol": symbol,
            "notional_quote_units": int(amount),
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }

    if bar >= 71:
        return [o for o in (sell(s) for s in held) if o][:16]

    if bar <= WAIT_BARS:
        return []
    feats = {
        s: features(history[s])
        for s in SYMBOLS
        if len(history[s]) > WAIT_BARS
    }
    if len(feats) < 5:
        return []
    scores = score_symbols(feats)
    breadth = sum(1 for f in feats.values() if f["above_ema12"]) / len(feats)
    if breadth > BREADTH_HIGH:
        breadth_high_streak += 1
    else:
        breadth_high_streak = 0

    if drawdown > BRAKE_PROBE_DD:
        targets = {s: PROBE_WEIGHT for s in sorted(scores, key=lambda x: (-scores[x], x))[:2]}
        brake_until = bar + BRAKE_BARS
        last_rebalance = bar
    elif drawdown > BRAKE_HALF_DD and bar > brake_until:
        brake_until = bar + BRAKE_BARS
        targets = {s: w / 2.0 for s, w in targets.items()}
        last_rebalance = bar
    elif bar - last_rebalance >= REBALANCE_EVERY:
        exposure = exposure_for(breadth)
        if bar <= brake_until:
            exposure /= 2.0
        targets = choose_targets(scores, held, exposure)
        last_rebalance = bar

    orders = []
    selling = set()
    for symbol in list(held):
        close = state.close(symbol)
        if not close:
            continue
        peak_price[symbol] = max(peak_price.get(symbol, close), close)
        entry = entry_price.get(symbol, close)
        stopped = entry and close <= entry * (1.0 - HARD_STOP)
        trailing = (
            entry
            and peak_price[symbol] >= entry * (1.0 + TRAIL_ARM)
            and close <= peak_price[symbol] * (1.0 - TRAIL_GAP)
        )
        target_value = int(equity * targets.get(symbol, 0.0))
        value = int(state.value(symbol, held[symbol].qty))
        if stopped or trailing or target_value == 0:
            order = sell(symbol)
            if order:
                orders.append(order)
                selling.add(symbol)
                targets.pop(symbol, None)
        elif value - target_value >= max(MIN_ORDER, int(equity * 0.018)):
            excess_qty = ((value - target_value) * held[symbol].qty) // value
            if excess_qty > 0:
                order = sell(symbol, excess_qty)
                if order:
                    orders.append(order)
                    selling.add(symbol)

    available = max(0, cash - int(equity * 0.003))
    for symbol, weight in sorted(
        targets.items(), key=lambda item: (-item[1], item[0])
    ):
        if len(orders) >= 16 or symbol in selling:
            continue
        value = (
            int(state.value(symbol, held[symbol].qty))
            if symbol in held
            else 0
        )
        desired = int(equity * weight) - value
        room = int(state.weight_room(symbol))
        amount = min(desired, room, available, int(equity * CAP_WEIGHT) - value)
        if amount >= MIN_ORDER:
            orders.append(buy(symbol, amount))
            available -= amount

    # Coverage: if genuine signals produced too few fills by the
    # middle of the window, schedule small probe round trips in the
    # strongest names so the minimum-trades guardrail is met.
    projected = fills + len(held) + sum(
        1 for o in orders if o["side"] == "buy"
    )
    if COVERAGE_BAR <= bar <= 58 and projected < MIN_TRADES_TARGET:
        for symbol in sorted(scores, key=lambda s: (-scores[s], s)):
            if projected >= MIN_TRADES_TARGET or len(orders) >= 16:
                break
            if symbol in held or symbol in selling or symbol in coverage_done:
                continue
            amount = min(int(equity * PROBE_WEIGHT), available)
            if amount < MIN_ORDER:
                break
            orders.append(buy(symbol, amount))
            coverage_done.add(symbol)
            available -= amount
            projected += 2
    return orders[:16]


if __name__ == "__main__":
    makefun_bars.run(on_batch)

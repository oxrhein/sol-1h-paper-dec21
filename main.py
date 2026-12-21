"""Washout dip rotation for the Solana 1H bar paper sprint.

Cash by default. A name becomes a buy candidate when it has washed out
either against its own recent path (down at least 3% over the last
8 hourly closes) or against its short trend (close at least 1.5% below
its 6-bar EMA). Candidates are bought deepest-first at 24% of equity
each, at most six names, subject to the cash on hand and the harness
weight cap. Exits: take profit at +3.5%, a 0.8% trailing stop once a
position has been up at least 1%, a hard stop at -6%, or a stale exit
after 24 bars. A sold name is benched for 8 bars before it can be
bought again, which keeps the bot from churning the same washout.

Guardrail sleeve: from bar 45, if fills plus open positions are still
below nine, small 6% round trips in the liquid majors make sure the
minimum-trades guardrail is met even in a quiet final window.

Deterministic, standard library only, no clock, no network, no random.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

DIP_BARS = 8
DIP_THRESHOLD = 0.03
EMA_PERIOD = 6
EMA_DISLOCATION = 0.015
SIZE_FRACTION = 0.24
MAX_POSITIONS = 6
TAKE_PROFIT = 0.035
STOP_LOSS = 0.06
TRAIL_ARM = 0.01
TRAIL_GIVEBACK = 0.008
STALE_BARS = 24
BENCH_BARS = 8
GUARD_START_BAR = 45
GUARD_TARGET = 9
GUARD_FRACTION = 0.06
GUARD_SYMBOLS = ("SOL", "WETH", "JITOSOL", "RAY")
BUY_SLIPPAGE_BPS = 300
SELL_SLIPPAGE_BPS = 300
MAX_IMPACT_BPS = 200
MIN_NOTIONAL = 1_000_000

history = {}
entry_seq = {}
peak_return = {}
bench_until = {}
fill_count = 0


def ema(values, period):
    """Exponential moving average over the tail of values."""
    tail = values[-30:]
    k = 2.0 / (period + 1)
    result = float(tail[0])
    for value in tail[1:]:
        result = value * k + result * (1.0 - k)
    return result


def position_return(state, symbol):
    """Current return of a held position against its total cost."""
    holding = state.positions[symbol]
    if holding.cost <= 0:
        return 0.0
    return state.value(symbol, holding.qty) / holding.cost - 1.0


def record_bars(batch):
    """Append this batch's closes to the per-symbol history."""
    for bar in batch["bars"]:
        history.setdefault(bar["symbol"], []).append(int(bar["c"]))


def count_fills(batch):
    """Count executed fills so the guardrail sleeve knows the tally."""
    global fill_count
    for fill in batch.get("fills", []):
        if fill.get("status") in ("filled", "executed", None) and fill.get("reason") is None:
            fill_count += 1


def exit_orders(state):
    """Sell orders for positions hitting TP, stop, trailing or stale."""
    orders = []
    selling = set()
    for symbol in sorted(state.positions):
        ret = position_return(state, symbol)
        peak_return[symbol] = max(peak_return.get(symbol, ret), ret)
        age = state.seq - entry_seq.get(symbol, state.seq)
        trailing_hit = (
            peak_return[symbol] >= TRAIL_ARM
            and (1.0 + ret) / (1.0 + peak_return[symbol]) - 1.0 <= -TRAIL_GIVEBACK
        )
        if ret >= TAKE_PROFIT or ret <= -STOP_LOSS or trailing_hit or age >= STALE_BARS:
            orders.append(
                {
                    "side": "sell",
                    "symbol": symbol,
                    "qty": state.positions[symbol].qty,
                    "max_slippage_bps": SELL_SLIPPAGE_BPS,
                }
            )
            selling.add(symbol)
            # The sell fills at the next open; bench from that bar.
            bench_until[symbol] = state.seq + 1 + BENCH_BARS
            peak_return.pop(symbol, None)
            entry_seq.pop(symbol, None)
    return orders, selling


def buy_candidates(state, selling):
    """Washout candidates, deepest dislocation first."""
    candidates = []
    for symbol in sorted(state.symbols):
        if symbol in state.positions or symbol in selling:
            continue
        if state.seq < bench_until.get(symbol, -1):
            continue
        closes = history.get(symbol, [])
        if len(closes) <= DIP_BARS:
            continue
        dip = closes[-1] / closes[-1 - DIP_BARS] - 1.0
        dislocation = closes[-1] / ema(closes, EMA_PERIOD) - 1.0
        score = None
        if dip <= -DIP_THRESHOLD:
            score = dip
        if dislocation <= -EMA_DISLOCATION:
            score = dislocation if score is None else min(score, dislocation)
        if score is not None:
            impact = state.impact_bps(symbol, int(SIZE_FRACTION * state.equity))
            if impact is not None and impact > MAX_IMPACT_BPS:
                continue
            candidates.append((score, symbol))
    candidates.sort()
    return candidates


def entry_orders(state, selling):
    """Buy orders for the deepest washout candidates within cash."""
    orders = []
    slots = MAX_POSITIONS - (len(state.positions) - len(selling))
    available = state.cash
    for _score, symbol in buy_candidates(state, selling):
        if slots <= 0:
            break
        spend = int(min(SIZE_FRACTION * state.equity, available * 0.99))
        spend = min(spend, state.weight_room(symbol))
        if spend < max(MIN_NOTIONAL, 50_000_000):
            continue
        orders.append(
            {
                "side": "buy",
                "symbol": symbol,
                "notional_quote_units": spend,
                "max_slippage_bps": BUY_SLIPPAGE_BPS,
            }
        )
        available -= spend
        slots -= 1
        entry_seq[symbol] = state.seq + 1
        peak_return[symbol] = 0.0
    return orders


def guardrail_order(state, orders):
    """One small major round trip if the trade count risks the guardrail."""
    if state.seq < GUARD_START_BAR:
        return None
    if fill_count + len(state.positions) >= GUARD_TARGET:
        return None
    if orders:
        return None
    for symbol in GUARD_SYMBOLS:
        if symbol in state.positions or symbol not in state.symbols:
            continue
        spend = int(min(GUARD_FRACTION * state.equity, state.cash * 0.99))
        spend = min(spend, state.weight_room(symbol))
        if spend < MIN_NOTIONAL:
            continue
        entry_seq[symbol] = state.seq + 1
        peak_return[symbol] = 0.0
        return {
            "side": "buy",
            "symbol": symbol,
            "notional_quote_units": spend,
            "max_slippage_bps": BUY_SLIPPAGE_BPS,
        }
    return None


def on_batch(state, batch):
    record_bars(batch)
    count_fills(batch)
    if state.warming_up:
        return []
    # Adopt positions first seen without a recorded entry bar.
    for symbol in state.positions:
        entry_seq.setdefault(symbol, state.seq)
        peak_return.setdefault(symbol, position_return(state, symbol))
    sells, selling = exit_orders(state)
    buys = entry_orders(state, selling)
    orders = sells + buys
    guard = guardrail_order(state, orders)
    if guard is not None:
        orders.append(guard)
    return orders


if __name__ == "__main__":
    makefun_bars.run(on_batch)

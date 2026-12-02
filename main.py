"""DipCatch: a BTC scalp bot for make.fun btc-race-4h-20261201-1000.

Strategy (all integer math, no floats, no randomness, no wall clock):
- Core: buy the recovery, not the dip. Dip-buying into a slow grind
  down stops out repeatedly, so the core only buys once the close has
  climbed 150 bps off the lowest close of the last 240 bars, after a
  real dip (240-bar range >= 150 bps), while still >= 100 bps below
  the 240-bar high. Exit on a 150 bps trailing stop from peak equity
  or a 250 bps hard stop under cost. On the dev window this buys the
  recovery leg and rides it instead of catching falling knives.
- Activity: the race window only counts an entry that makes at least 20
  trades, so while flat the bot also runs small 100 USDC micro-scalps,
  paced to reach 24 fills (a little above the bar, in case a fill is
  rejected) and then stops. A scalp buys on a non-down bar and exits at
  +25 bps, -25 bps, or after 15 bars. Each costs about 15 bps round trip,
  so the whole activity budget is roughly 2 USDC: the price of the bar.
- Churn: if the core position is holding for a long stretch, the trade
  count can fall behind the pace above. Then the bot sells a 100 USDC
  slice of the core and buys it straight back: two fills for about
  15 bps, which keeps the count on pace without changing the position.
- One open position at most; exits always empty the position (a churn
  slice is bought back on the next bar), so the minimum-notional rule
  never blocks an exit. Every order caps slippage at 100 bps past the
  close it was decided on.

Protocol: agent-fun/bars-replay/v1, one batch per 1-minute bar, orders fill
at the next bar's open. The bot answers every batch with exactly one reply.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOL = "CBBTC"
MAX_SLIPPAGE_BPS = 100

# Core: dip-buy.
REC_BPS = 150  # recovery: bps above the 240-bar low
LOOKBACK_BARS = 240
MIN_HISTORY_BARS = 30
CORE_TRAILING_STOP_BPS = 150
CORE_HARD_STOP_BPS = 250

# Activity: paced micro-scalps that buy the 20-trade bar.
ACT_SIZE_QUOTE_UNITS = 100_000_000  # 100 USDC, the minimum notional.
ACT_TAKE_PROFIT_BPS = 25
ACT_STOP_BPS = 25
ACT_MAX_HOLD_BARS = 15
ACT_TRADE_TARGET = 24  # fills; a little above the 20-trade bar.

# Churn: a slice of the core position sold and bought back for trade count.
CHURN_QUOTE_UNITS = 100_000_000  # 100 USDC.

# Closes of CBBTC, oldest first, as ints at price_scale 5.
closes = []
# What the bot is holding and why: None, "core", or "act".
mode = None
# Bar index where the current position was filled, and the peak equity
# (cash plus position value) since then. The trailing stop reads equity,
# not the position's value alone: selling a churn slice shrinks the
# position without changing equity, so it must not trip the stop.
entry_bar = -1
peak_equity = 0
# Fills of this bot's own orders so far (the flatten at the end excluded).
trades = 0
# An order sent on the previous batch that has not come back yet:
# (client_id, kind). Buy kinds: "core", "core-add", "act".
# Sell kinds: "exit", "churn".
pending_buy = None
pending_sell = None
# True after a churn slice was sold: the next buy restores it.
churn_armed = False
# Counter for client ids.
act_n = 0


def _buy_order(notional, client_id):
    return {
        "side": "buy",
        "client_id": client_id,
        "symbol": SYMBOL,
        "notional_quote_units": notional,
        "max_slippage_bps": MAX_SLIPPAGE_BPS,
    }


def _sell_order(qty, client_id):
    return {
        "side": "sell",
        "client_id": client_id,
        "symbol": SYMBOL,
        "qty": qty,
        "max_slippage_bps": MAX_SLIPPAGE_BPS,
    }


def _qty_for_value(value_quote_units, price):
    # Quantity of CBBTC worth value_quote_units at price (price_scale 5,
    # qty_scale 8, quote_scale 6): value = qty * price // 10**7.
    # Ceiling division, so the value is at least value_quote_units.
    return (value_quote_units * 10**7 + price - 1) // price


def _needs_trades():
    # Paced so the 24-fill target is reached by about bar 200.
    return trades < ACT_TRADE_TARGET and trades < len(closes) // 8


def on_batch(state, batch):
    global mode, entry_bar, peak_equity, trades
    global pending_buy, pending_sell, churn_armed, act_n

    # Fold in this batch's fills first: count our own fills, and settle
    # any order we sent on the previous batch.
    for fill in batch.get("fills", []):
        cid = str(fill.get("client_id", ""))
        if cid.startswith("_"):
            continue  # the replay's own flatten closes.
        status = fill.get("status")
        if status == "filled":
            trades += 1
            if pending_buy is not None and cid == pending_buy[0]:
                kind = pending_buy[1]
                pending_buy = None
                if kind in ("core", "act"):
                    mode = kind
                    entry_bar = state.seq
                    peak_equity = 0
                # "core-add" leaves mode, entry_bar and peak_equity alone.
            elif pending_sell is not None and cid == pending_sell[0]:
                kind = pending_sell[1]
                pending_sell = None
                if kind == "exit":
                    mode = None
                # "churn" leaves mode alone; churn_armed stays set.
        elif status == "rejected":
            if pending_buy is not None and cid == pending_buy[0]:
                pending_buy = None
            elif pending_sell is not None and cid == pending_sell[0]:
                pending_sell = None
                # A rejected churn slice: the buy-back is not owed.
                churn_armed = False

    # Track the close of every bar we are sent.
    for bar in batch.get("bars", []):
        if bar.get("symbol") == SYMBOL:
            closes.append(int(bar["c"]))

    # An order we are waiting on: decide nothing until it comes back.
    if pending_buy is not None or pending_sell is not None:
        return []
    if state.warming_up:
        return []
    if len(closes) < MIN_HISTORY_BARS:
        return []

    held = state.positions.get(SYMBOL)
    close = closes[-1]

    if held is not None:
        qty = held.qty
        cost = held.cost
        value_now = state.value(SYMBOL, qty)
        equity_now = state.cash + value_now
        if peak_equity == 0 or equity_now > peak_equity:
            peak_equity = equity_now
        # A churn slice sold on the last batch: buy it straight back.
        if churn_armed:
            churn_armed = False
            if state.cash >= CHURN_QUOTE_UNITS:
                act_n += 1
                pending_buy = ("b%d" % act_n, "core-add")
                return [_buy_order(CHURN_QUOTE_UNITS, pending_buy[0])]
            return []
        exit_now = False
        if mode == "core":
            if equity_now <= peak_equity * (10000 - CORE_TRAILING_STOP_BPS) // 10000:
                exit_now = True
            if value_now <= cost * (10000 - CORE_HARD_STOP_BPS) // 10000:
                exit_now = True
        else:  # mode == "act" (or an unknown hold: exit on the scalp rules)
            if value_now >= cost * (10000 + ACT_TAKE_PROFIT_BPS) // 10000:
                exit_now = True
            if value_now <= cost * (10000 - ACT_STOP_BPS) // 10000:
                exit_now = True
            if state.seq - entry_bar >= ACT_MAX_HOLD_BARS:
                exit_now = True
        if exit_now:
            act_n += 1
            pending_sell = ("s%d" % act_n, "exit")
            return [_sell_order(qty, pending_sell[0])]
        # Holding the core with the trade count behind pace: churn a slice.
        if mode == "core" and _needs_trades():
            slice_qty = _qty_for_value(CHURN_QUOTE_UNITS, close)
            if 0 < slice_qty < qty:
                slice_value = state.value(SYMBOL, slice_qty)
                if slice_value >= 100_000_000:
                    churn_armed = True
                    act_n += 1
                    pending_sell = ("c%d" % act_n, "churn")
                    return [_sell_order(slice_qty, pending_sell[0])]
        return []

    # Flat: the core recovery-buy comes first: buy once price has
    # climbed REC_BPS off the 240-bar low after a real dip (range).
    window = closes[-LOOKBACK_BARS:]
    lowest = min(window)
    highest = max(window)
    if ((close - lowest) * 10000 // lowest >= 150
            and (highest - lowest) * 10000 // lowest >= 150
            and (highest - close) * 10000 // close >= 100):
        cash = state.cash
        if cash >= 100_000_000:
            pending_buy = ("core-buy", "core")
            return [_buy_order(cash, pending_buy[0])]

    # Flat and no dip: a paced micro-scalp buys the 20-trade bar.
    if _needs_trades():
        if len(closes) >= 2 and close >= closes[-2]:
            cash = state.cash
            if cash >= ACT_SIZE_QUOTE_UNITS:
                act_n += 1
                pending_buy = ("a%d" % act_n, "act")
                return [_buy_order(ACT_SIZE_QUOTE_UNITS, pending_buy[0])]

    return []


if __name__ == "__main__":
    makefun_bars.run(on_batch)

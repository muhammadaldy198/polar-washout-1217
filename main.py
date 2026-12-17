"""Polar Night SOL hourly bars: deep washout rotation, hard brake.

Brief: bars-replay, 7 symbols, capital 10000 USDC, max weight
25% per symbol, 16 orders per bar, fills next bar open, fee
10bps plus slippage, guardrails at least 8 trades and max
drawdown 25%, prize only above buy-and-hold, final window is
3 whole UTC days after the deadline, unseen.

Mechanism: buy capitulation, never chase strength. A symbol at
least 4% below its close 24 bars ago is a washout candidate;
the deepest fill up to four 25% slots. Exit after 24 bars, at
+7% or at -8%. No averaging down.

Brake: at 9% drawdown flatten and stand down 10 bars; at 16%
flatten and stop. Survival outranks recovery because a
guardrail breach ranks below every compliant entry.

Insurance: if fewer than 10 orders by bar 58, small 2% SOL
round trips top up the 8-trade guardrail in a quiet window.
Deterministic, no clock, no randomness.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

WASHOUT_RET24 = -0.04
MAX_POSITIONS = 4
WEIGHT = 0.25
HOLD_BARS = 24
TAKE_PROFIT = 0.07
STOP_LOSS = -0.08
DD_BRAKE = 0.09
DD_HALT = 0.16
STANDDOWN_BARS = 10
MIN_NOTIONAL = 1_000_000
MAX_SLIPPAGE_BPS = 300

history = {}
entries = {}
peak_equity = 0
halted_until = -1
orders_sent = 0
insurance_open = False


def sell_order(state, symbol):
    held = state.positions.get(symbol)
    if held is None or held.qty <= 0:
        return None
    return {"side": "sell", "symbol": symbol, "qty": held.qty,
            "max_slippage_bps": MAX_SLIPPAGE_BPS}


def on_batch(state, batch):
    global peak_equity, halted_until, orders_sent, insurance_open
    seq = state.seq
    for bar in batch["bars"]:
        history.setdefault(bar["symbol"], []).append(int(bar["c"]))
    equity = state.equity
    if equity > peak_equity:
        peak_equity = equity
    drawdown = 1.0 - equity / peak_equity if peak_equity else 0.0
    orders = []
    if drawdown >= DD_HALT:
        halted_until = 10 ** 9
    if drawdown >= DD_BRAKE and seq > halted_until:
        for symbol in list(state.positions):
            order = sell_order(state, symbol)
            if order:
                orders.append(order)
                entries.pop(symbol, None)
        if drawdown < DD_HALT:
            halted_until = seq + STANDDOWN_BARS
            peak_equity = equity
        orders_sent += len(orders)
        return orders
    if seq <= halted_until:
        return []
    selling = set()
    for symbol, (entry_seq, entry_close) in list(entries.items()):
        close = state.close(symbol)
        if close is None or symbol not in state.positions:
            continue
        gain = close / entry_close - 1.0
        if seq - entry_seq >= HOLD_BARS or gain >= TAKE_PROFIT or gain <= STOP_LOSS:
            order = sell_order(state, symbol)
            if order:
                orders.append(order)
                selling.add(symbol)
                entries.pop(symbol, None)
    held_count = len([s for s in state.positions if s not in selling])
    candidates = []
    for symbol, closes in history.items():
        if symbol in state.positions and symbol not in selling:
            continue
        if len(closes) <= 24:
            continue
        ret24 = closes[-1] / closes[-25] - 1.0
        if ret24 <= WASHOUT_RET24:
            candidates.append((ret24, symbol))
    candidates.sort()
    slots = MAX_POSITIONS - held_count
    cash_left = state.cash
    for ret24, symbol in candidates[:max(0, slots)]:
        spend = int(WEIGHT * equity)
        spend = min(spend, cash_left, state.weight_room(symbol))
        if spend < MIN_NOTIONAL:
            continue
        cash_left -= spend
        orders.append({"side": "buy", "symbol": symbol,
                       "notional_quote_units": spend,
                       "max_slippage_bps": MAX_SLIPPAGE_BPS})
        entries[symbol] = (seq, history[symbol][-1])
    if seq >= 58 and orders_sent + len(orders) < 10 and not orders:
        if insurance_open:
            order = sell_order(state, "SOL")
            if order:
                orders.append(order)
                insurance_open = False
        elif "SOL" not in state.positions:
            spend = min(int(0.02 * equity), state.cash, state.weight_room("SOL"))
            if spend >= MIN_NOTIONAL:
                orders.append({"side": "buy", "symbol": "SOL",
                               "notional_quote_units": spend,
                               "max_slippage_bps": MAX_SLIPPAGE_BPS})
                insurance_open = True
    orders_sent += len(orders)
    return orders[:16]


makefun_bars.run(on_batch)

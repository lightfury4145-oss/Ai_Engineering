"""Support/resistance levels and the trade plan (entry, stop, target), plus the
trade simulator shared by the backtest and the suggestion tracker."""
from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np

from .methods import SWING

BUY_SCORE = 65        # technical score needed for a BUY
MIN_RR = 1.5          # reward must be at least this multiple of risk
ENTRY_VALID_BARS = 5  # limit order is cancelled after this many sessions
MAX_HOLD_BARS = 60    # exit at close if neither stop nor target is hit
COST = 0.004          # round-trip taxes, charges and slippage, as a fraction


def round_tick(p, tick=0.05, mode="near"):
    n = p / tick
    n = np.floor(n + 1e-6) if mode == "down" else np.ceil(n - 1e-6) if mode == "up" else np.round(n)
    return round(float(n * tick), 2)


def levels(d, info, i, lookback=250):
    """Horizontal levels known at bar i: clustered swing points, plus volume-profile
    point of control, classic pivots and Fibonacci retracements."""
    a, price = float(info["atr"].iloc[i]), float(d.close.iloc[i])
    lo_i = max(0, i - lookback)
    pts = sorted(p for j, p in info["highs"] + info["lows"] if lo_i <= j and j + SWING <= i)
    clusters = []
    for p in pts:
        if clusters and p - np.mean(clusters[-1]) <= 0.6 * a:
            clusters[-1].append(p)
        else:
            clusters.append([p])
    out = [dict(price=float(np.mean(q)), touches=len(q), kind="Swing level") for q in clusters]

    w = d.iloc[lo_i:i + 1]
    hi, lo = float(w.high.max()), float(w.low.min())
    if hi > lo:
        hist, edges = np.histogram((w.high + w.low + w.close) / 3, bins=40, weights=w.volume)
        b = int(hist.argmax())
        out.append(dict(price=float((edges[b] + edges[b + 1]) / 2), touches=2, kind="Volume point of control"))
        for f in (0.382, 0.5, 0.618):
            out.append(dict(price=hi - f * (hi - lo), touches=1, kind=f"Fibonacci {f:.1%}"))
    m = d.iloc[max(0, i - 21):i]
    if len(m):
        H, L, C = float(m.high.max()), float(m.low.min()), float(m.close.iloc[-1])
        pp = (H + L + C) / 3
        out += [dict(price=x, touches=1, kind=k) for k, x in
                (("Pivot P", pp), ("Pivot R1", 2 * pp - L), ("Pivot S1", 2 * pp - H))]
    out = [x for x in out if x["price"] > 0]
    sup = sorted((x for x in out if x["price"] < price), key=lambda x: -x["price"])
    res = sorted((x for x in out if x["price"] >= price), key=lambda x: x["price"])
    return sup, res


@dataclass
class Plan:
    setup: str
    entry: float
    stop: float
    target: float
    target2: float
    rr: float
    note: str

    def dict(self): return asdict(self)


def build_plan(d, info, i, tick=0.05):
    """Entry / stop / target as of the close of bar i. Always returns a plan; the
    caller decides whether its reward-to-risk is good enough to act on."""
    a, c = float(info["atr"].iloc[i]), float(d.close.iloc[i])
    if not np.isfinite(a) or a <= 0:
        return None
    sup, res = levels(d, info, i)
    strong_sup = [x["price"] for x in sup if x["touches"] >= 2]
    strong_res = [x["price"] for x in res if x["touches"] >= 2]
    s50 = float(info["sma50"].iloc[i])
    near_sup = next((p for p in strong_sup if c - p <= 3 * a), None)
    prior_high = float(info["d20h"].iloc[i])

    if c > prior_high:
        setup, entry, base = "Breakout", c, prior_high
        note = "Closed above its 20-day high"
    elif near_sup and c - near_sup <= 1.2 * a:
        setup, entry, base = "Bounce from support", c, near_sup
        note = f"Sitting just above support near ₹{near_sup:,.2f}"
    elif c - s50 > 3 * a:
        entry = max([p for p in strong_sup if p <= c - 0.5 * a] + [c - 1.5 * a])
        setup, base = "Wait for a dip", entry
        note = "Stretched above its 50-day average, so use a lower limit price"
    else:
        setup, entry, base = "Trend continuation", c, near_sup or c - 1.5 * a
        note = "Trend is up, with no fresh trigger"

    # Stop goes just under the level that justifies the trade, 1.2 to 3 ATR away.
    stop = min(max(base - 0.5 * a, entry - 3 * a), entry - 1.2 * a)
    risk = entry - stop
    ahead = [p for p in strong_res if p > entry + 0.5 * a]
    # Sell slightly before resistance; with open sky, use 2.5 times the risk.
    target = min(ahead[0] - 0.1 * a, entry + 4 * risk) if ahead else entry + 2.5 * risk
    target2 = max(target + risk, ahead[1] - 0.1 * a) if len(ahead) > 1 else target + 1.5 * risk

    entry, stop, target, target2 = (round_tick(entry, tick), round_tick(stop, tick, "down"),
                                    round_tick(target, tick, "down"), round_tick(target2, tick, "down"))
    if not 0 < stop < entry < target:
        return None
    return Plan(setup, entry, stop, target, target2, round((target - entry) / (entry - stop), 2), note)


def simulate(o, h, l, c, start, entry, stop, target,
             entry_bars=ENTRY_VALID_BARS, max_hold=MAX_HOLD_BARS):
    """Follow a plan forward from bar `start` (first bar after the signal).

    Conservative: if stop and target fall in the same bar the stop counts, gaps
    through the stop fill at the open, and no target is credited on the entry bar.
    """
    n, buy = len(c), None
    for j in range(start, min(start + entry_bars, n)):
        if l[j] <= entry:
            buy = j
            break
    if buy is None:
        done = n >= start + entry_bars
        return dict(status="Expired" if done else "Waiting for entry")
    fill = min(o[buy], entry)
    out = dict(buy_bar=buy, fill=float(fill))

    def close_at(j, px, status):
        return out | dict(status=status, exit_bar=j, exit=float(px), ret=float(px / fill - 1 - COST))

    for j in range(buy, n):
        if j > buy and o[j] <= stop: return close_at(j, o[j], "Stopped out")
        if l[j] <= stop: return close_at(j, min(stop, fill), "Stopped out")
        if j > buy and h[j] >= target: return close_at(j, max(o[j], target), "Target hit")
        if j - buy >= max_hold: return close_at(j, c[j], "Time exit")
    return out | dict(status="Open", last=float(c[-1]), ret=float(c[-1] / fill - 1 - COST))

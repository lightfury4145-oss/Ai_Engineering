"""Replays the chart rules over history, using the same code as the live advice.

Fundamentals are NOT tested: free sources only give today's figures, and testing
the past with them would be cheating. Stocks delisted since then are missing too,
which flatters the results.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .data import NIFTY
from .methods import MIN_BARS, analyse, score
from .plan import BUY_SCORE, ENTRY_VALID_BARS, MIN_RR, build_plan, simulate


def trades_for(d, index_close, regime, min_price=0, min_turnover=0, tick=0.05):
    votes, info = analyse(d, index_close)
    s = score(votes).to_numpy()
    reg = np.ones(len(d), bool) if regime is None else \
        regime.reindex(d.index, method="ffill").fillna(True).to_numpy(bool)
    ok = (s >= np.where(reg, BUY_SCORE, BUY_SCORE + 5)) & (d.close.to_numpy() >= min_price) \
        & (info["turnover"].fillna(0).to_numpy() >= min_turnover)
    ohlc = [d[x].to_numpy() for x in ("open", "high", "low", "close")]
    out, i, n = [], MIN_BARS, len(d)
    while i < n - 1:
        if not ok[i]:
            i += 1
            continue
        p = build_plan(d, info, i, tick)
        if p is None or p.rr < MIN_RR:
            i += 1
            continue
        r = simulate(*ohlc, i + 1, p.entry, p.stop, p.target)
        if r["status"] in ("Expired", "Waiting for entry"):
            i += ENTRY_VALID_BARS
            continue
        if r["status"] == "Open":
            break  # outcome unknown
        out.append(dict(setup=p.setup, status=r["status"], ret=r["ret"], bars=r["exit_bar"] - r["buy_bar"],
                        buy=d.index[r["buy_bar"]], exit=d.index[r["exit_bar"]], score=float(s[i]),
                        r=(r["exit"] - r["fill"]) / (p.entry - p.stop)))
        i = r["exit_bar"] + 1
    return out


def month_interval(t, col, draws=2000):
    """95% range for the mean, resampling whole months because trades in the same
    month rise and fall together."""
    groups = [g.to_numpy() for _, g in t.groupby(t.buy.dt.to_period("M"))[col]]
    if len(groups) < 6:
        return None
    sums, counts = np.array([g.sum() for g in groups]), np.array([len(g) for g in groups])
    pick = np.random.default_rng(0).integers(0, len(groups), (draws, len(groups)))
    lo, hi = np.percentile(sums[pick].sum(1) / counts[pick].sum(1), [2.5, 97.5])
    return [round(100 * float(lo), 2), round(100 * float(hi), 2)]


def summary(t):
    wins, losses = t.ret[t.ret > 0].sum(), -t.ret[t.ret <= 0].sum()
    return dict(trades=len(t), win_rate=round(100 * float((t.ret > 0).mean()), 1),
                target_rate=round(100 * float((t.status == "Target hit").mean()), 1),
                avg=round(100 * float(t.ret.mean()), 2), avg_r=round(float(t.r.mean()), 2),
                excess=round(100 * float(t.excess.mean()), 2),
                profit_factor=round(float(wins / losses), 2) if losses > 0 else None,
                bars=round(float(t.bars.mean()), 1))


def run(store, source, symbols, progress, min_price=0, min_turnover=0):
    ix = store.candles(source, NIFTY)
    index_close = ix.close if len(ix) else None
    regime = (ix.close >= ix.close.rolling(200).mean()) | ix.close.rolling(200).mean().isna() if len(ix) else None
    trades, daily = [], {}
    for n, sym in enumerate(symbols):
        progress(n, len(symbols), sym)
        d = store.candles(source, sym)
        if len(d) < MIN_BARS + 60:
            continue
        # Clip so one bad print cannot distort the comparison basket.
        liquid = ((d.close * d.volume).rolling(20).mean().shift() >= min_turnover) & (d.close.shift() >= min_price)
        daily[sym] = d.close.pct_change(fill_method=None).clip(-0.25, 0.25).where(liquid)
        trades += [dict(t, symbol=sym) for t in trades_for(d, index_close, regime, min_price, min_turnover)]
    if len(trades) < 30:
        return dict(trades=len(trades), verdict="Too few trades to judge.", overall=None)
    t = pd.DataFrame(trades)
    # Yardstick: holding the average liquid stock over the same days. It pays no costs,
    # because someone who simply holds does not trade. It starts at the close of the buy
    # day: a limit order fills after a fall, and counting that fall against the yardstick
    # made random prices look like a winning strategy.
    basket = (1 + pd.DataFrame(daily).mean(axis=1).fillna(0)).cumprod()
    t["excess"] = t.ret - (basket.reindex(t.exit).to_numpy() / basket.reindex(t.buy).to_numpy() - 1)
    ci = month_interval(t, "excess")
    if ci is None:
        verdict = "Too few months of trades to judge."
    elif ci[0] > 0:
        verdict = "Beat simply holding the average stock over the same days, by more than luck would explain."
    elif ci[1] < 0:
        verdict = "Did WORSE than simply holding the average stock over the same days. Do not rely on these signals."
    else:
        verdict = "No proven edge: the result is within the range luck alone would give."
    by = lambda col: [dict(name=str(k), **summary(g)) for k, g in t.groupby(col)]
    t["year"] = t.buy.dt.year
    t["band"] = pd.cut(t.score, [0, 70, 75, 101], right=False, labels=["65-70", "70-75", "75+"])
    return dict(trades=len(t), stocks=len(daily), first=f"{t.buy.min():%b %Y}", last=f"{t.exit.max():%b %Y}",
                overall=summary(t), excess_ci=ci, verdict=verdict, by_setup=by("setup"), by_year=by("year"),
                by_score=[dict(name=str(k), **summary(g)) for k, g in t.groupby("band", observed=True)])

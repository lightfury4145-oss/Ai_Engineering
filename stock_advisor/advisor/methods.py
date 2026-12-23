"""Technical analysis methods.

Every method returns one vote per bar in [-1, +1] (bearish .. bullish), or NaN
while it lacks history. A vote on bar i uses data up to and including bar i only
(swing points are used only once confirmed), so the backtester can run exactly
the code that produces live advice.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

SWING = 5  # bars needed on each side to confirm a swing high/low
MIN_BARS = 220

GROUP_WEIGHTS = {"Trend": 0.30, "Momentum": 0.25, "Volume": 0.15,
                 "Price structure": 0.20, "Volatility": 0.10}


# ---------- helpers ----------
def sma(s, n): return s.rolling(n).mean()
def ema(s, n): return s.ewm(span=n, adjust=False, min_periods=n).mean()
def rma(s, n): return s.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
def clip(s): return s.clip(-1, 1)


def ratio(a, b):
    """a / b, with 0/0 and x/0 as NaN instead of inf."""
    return a / b.where(b != 0)


def windows(s, n, fn):
    """fn over every trailing window of n bars (rows of a 2-D view); far faster than rolling.apply."""
    out = np.full(len(s), np.nan)
    if len(s) >= n:
        out[n - 1:] = fn(np.lib.stride_tricks.sliding_window_view(s.to_numpy(float), n))
    return pd.Series(out, s.index)


def sign(cond_up, cond_down, valid):
    v = pd.Series(0.0, index=valid.index)
    v[cond_up] = 1.0
    v[cond_down] = -1.0
    return v.where(valid)


def hold(events, n):
    """Keep a one-off event (non-zero value) alive for n bars."""
    return events.where(events != 0).ffill(limit=n - 1).fillna(0.0)


def true_range(d):
    pc = d.close.shift()
    return pd.concat([d.high - d.low, (d.high - pc).abs(), (d.low - pc).abs()], axis=1).max(axis=1)


def atr(d, n=14): return rma(true_range(d), n)


def rsi(c, n=14):
    diff = c.diff()
    up, dn = rma(diff.clip(lower=0), n), rma(-diff.clip(upper=0), n)
    total = up + dn
    return (100 * ratio(up, total)).where(total != 0, 50.0).where(up.notna())


def macd(c):
    line = ema(c, 12) - ema(c, 26)
    sig = line.ewm(span=9, adjust=False, min_periods=9).mean()
    return line, sig, line - sig


def dmi(d, n=14):
    up, dn = d.high.diff(), -d.low.diff()
    plus = up.where((up > dn) & (up > 0), 0.0)
    minus = dn.where((dn > up) & (dn > 0), 0.0)
    a = atr(d, n)
    pdi, mdi = 100 * ratio(rma(plus, n), a), 100 * ratio(rma(minus, n), a)
    adx = rma(100 * ratio((pdi - mdi).abs(), pdi + mdi), n)
    return pdi, mdi, adx


def supertrend(d, n=10, mult=3.0):
    a = atr(d, n).to_numpy()
    mid = ((d.high + d.low) / 2).to_numpy()
    c = d.close.to_numpy()
    direction, line = np.full(len(c), np.nan), np.full(len(c), np.nan)
    up = lo = np.nan
    cur = 1
    for i in range(len(c)):
        if np.isnan(a[i]):
            continue
        bu, bl = mid[i] + mult * a[i], mid[i] - mult * a[i]
        up = bu if np.isnan(up) or bu < up or c[i - 1] > up else up
        lo = bl if np.isnan(lo) or bl > lo or c[i - 1] < lo else lo
        if c[i] > up: cur = 1
        elif c[i] < lo: cur = -1
        direction[i], line[i] = cur, lo if cur == 1 else up
    return pd.Series(direction, d.index), pd.Series(line, d.index)


def psar(d, step=0.02, cap=0.2):
    h, l = d.high.to_numpy(), d.low.to_numpy()
    out = np.full(len(h), np.nan)
    if len(h) < 2:
        return pd.Series(out, d.index)
    bull, sar, ep, af = True, l[0], h[0], step
    for i in range(1, len(h)):
        sar += af * (ep - sar)
        if bull:
            sar = min(sar, l[i - 1], l[max(i - 2, 0)])
            if l[i] < sar:
                bull, sar, ep, af = False, ep, l[i], step
            elif h[i] > ep:
                ep, af = h[i], min(af + step, cap)
        else:
            sar = max(sar, h[i - 1], h[max(i - 2, 0)])
            if h[i] > sar:
                bull, sar, ep, af = True, ep, h[i], step
            elif l[i] < ep:
                ep, af = l[i], min(af + step, cap)
        out[i] = 1 if bull else -1
    return pd.Series(out, d.index)


def swings(d, k=SWING):
    """Swing highs/lows as (bar, price) lists. A swing at bar j is only KNOWN at j+k."""
    w = 2 * k + 1
    hi = d.high == d.high.rolling(w, center=True).max()
    lo = d.low == d.low.rolling(w, center=True).min()
    h, l = d.high.to_numpy(), d.low.to_numpy()
    return ([(int(j), float(h[j])) for j in np.flatnonzero(hi)],
            [(int(j), float(l[j])) for j in np.flatnonzero(lo)])


# ---------- pattern scanners ----------
def candlesticks(d):
    """Net candlestick vote per bar, only where the preceding move gives it meaning."""
    o, h, l, c = d.open, d.high, d.low, d.close
    body, rng = (c - o).abs(), (h - l).replace(0, np.nan)
    upper, lower = h - np.maximum(o, c), np.minimum(o, c) - l
    fell, rose = c.shift(1) < c.shift(6), c.shift(1) > c.shift(6)
    po, pc = o.shift(), c.shift()
    small = body < 0.35 * rng
    bull = {
        "Hammer": small & (lower > 2 * body) & (upper < 0.25 * rng) & fell,
        "Bullish engulfing": (pc < po) & (c > o) & (c >= po) & (o <= pc) & fell,
        "Piercing line": (pc < po) & (c > o) & (o < pc) & (c > (po + pc) / 2) & (c < po) & fell,
        "Morning star": (c.shift(2) < o.shift(2)) & (body.shift(1) < 0.4 * body.shift(2))
                        & (c > o) & (c > (o.shift(2) + c.shift(2)) / 2) & (c.shift(2) < c.shift(7)),
        "Three white soldiers": (c > o) & (pc > po) & (c.shift(2) > o.shift(2)) & (c > pc)
                                & (pc > c.shift(2)) & (body > 0.5 * rng) & (body.shift() > 0.5 * rng.shift()),
    }
    bear = {
        "Shooting star": small & (upper > 2 * body) & (lower < 0.25 * rng) & rose,
        "Bearish engulfing": (pc > po) & (c < o) & (c <= po) & (o >= pc) & rose,
        "Dark cloud cover": (pc > po) & (c < o) & (o > pc) & (c < (po + pc) / 2) & (c > po) & rose,
        "Evening star": (c.shift(2) > o.shift(2)) & (body.shift(1) < 0.4 * body.shift(2))
                        & (c < o) & (c < (o.shift(2) + c.shift(2)) / 2) & (c.shift(2) > c.shift(7)),
        "Three black crows": (c < o) & (pc < po) & (c.shift(2) < o.shift(2)) & (c < pc)
                             & (pc < c.shift(2)) & (body > 0.5 * rng) & (body.shift() > 0.5 * rng.shift()),
    }
    b, s = pd.DataFrame(bull), pd.DataFrame(bear)
    vote = b.any(axis=1).astype(float) - s.any(axis=1).astype(float)
    names = [n for n in b if b[n].tail(3).any()] + [n for n in s if s[n].tail(3).any()]
    return hold(vote, 3), names


def chart_patterns(d, highs, lows, k=SWING):
    """Double top/bottom, head & shoulders (and inverse), triangle breakouts.

    Each fires on the close that breaks the pattern's trigger line."""
    c, n = d.close.to_numpy(), len(d)
    ev, names = np.zeros(n), {}
    H, L = [], []
    hq = {j + k: (j, p) for j, p in highs}
    lq = {j + k: (j, p) for j, p in lows}
    near = lambda a, b, t=0.03: abs(a - b) <= t * b

    def fire(i, v, name):
        ev[i] += v
        names[i] = name

    for i in range(1, n):
        if i in hq: H.append(hq[i])
        if i in lq: L.append(lq[i])
        up = lambda lvl: c[i - 1] <= lvl < c[i]
        dn = lambda lvl: c[i - 1] >= lvl > c[i]
        if len(L) >= 2 and i - L[-1][0] <= 40:
            (a, pa), (b, pb) = L[-2:]
            mid = [p for j, p in H if a < j < b]
            if mid and near(pb, pa) and 10 <= b - a <= 90 and max(mid) > 1.05 * pa and up(max(mid)):
                fire(i, 1, "Double bottom breakout")
        if len(H) >= 2 and i - H[-1][0] <= 40:
            (a, pa), (b, pb) = H[-2:]
            mid = [p for j, p in L if a < j < b]
            if mid and near(pb, pa) and 10 <= b - a <= 90 and min(mid) < 0.95 * pa and dn(min(mid)):
                fire(i, -1, "Double top breakdown")
        if len(L) >= 3 and i - L[-1][0] <= 40:
            (a, pa), (b, pb), (e, pe) = L[-3:]
            neck = [p for j, p in H if a < j < e]
            if neck and pb < 0.97 * min(pa, pe) and near(pa, pe, 0.05) and up(max(neck)):
                fire(i, 1, "Inverse head & shoulders")
        if len(H) >= 3 and i - H[-1][0] <= 40:
            (a, pa), (b, pb), (e, pe) = H[-3:]
            neck = [p for j, p in L if a < j < e]
            if neck and pb > 1.03 * max(pa, pe) and near(pa, pe, 0.05) and dn(min(neck)):
                fire(i, -1, "Head & shoulders")
        if len(H) >= 2 and len(L) >= 2 and i - max(H[-1][0], L[-1][0]) <= 25:
            if H[-1][1] <= 1.01 * H[-2][1] and L[-1][1] >= 0.99 * L[-2][1] and \
                    H[-1][1] - L[-1][1] < 0.8 * (H[-2][1] - L[-2][1]):
                if up(H[-1][1]): fire(i, 1, "Triangle breakout")
                elif dn(L[-1][1]): fire(i, -1, "Triangle breakdown")
    recent = [names[i] for i in sorted(names) if i >= n - 10]
    return hold(pd.Series(np.sign(ev), d.index), 10), recent


def swing_structure(n, highs, lows, k=SWING):
    """+1 while swings make higher highs and higher lows; -1 for lower highs and lower lows."""
    out = np.full(n, np.nan)
    hs, ls = np.full(n, np.nan), np.full(n, np.nan)
    for arr, pts in ((hs, highs), (ls, lows)):
        for (a, pa), (b, pb) in zip(pts, pts[1:]):
            if b + k < n:
                arr[b + k] = np.sign(pb - pa)
    hs, ls = pd.Series(hs).ffill(), pd.Series(ls).ffill()
    return ((hs + ls) / 2).to_numpy()


def divergence(d, osc, highs, lows, k=SWING):
    """Classic divergence between price swings and an oscillator."""
    ev, o = np.zeros(len(d)), osc.to_numpy()
    for (a, pa), (b, pb) in zip(lows, lows[1:]):
        if b + k < len(d) and b - a <= 60 and pb < pa and o[b] > o[a] + 3:
            ev[b + k] = 1
    for (a, pa), (b, pb) in zip(highs, highs[1:]):
        if b + k < len(d) and b - a <= 60 and pb > pa and o[b] < o[a] - 3:
            ev[b + k] = -1
    return hold(pd.Series(ev, d.index), 10)


# ---------- the method table ----------
def analyse(d: pd.DataFrame, index_close: pd.Series | None = None):
    """Run every method. Returns (votes, info).

    votes: DataFrame, one column per (group, method), one row per bar.
    info:  indicator series and swing points reused for levels and planning.
    """
    o, h, l, c, v = d.open, d.high, d.low, d.close, d.volume.astype(float)
    a = atr(d)
    highs, lows = swings(d)
    s20, s50, s150, s200 = sma(c, 20), sma(c, 50), sma(c, 150), sma(c, 200)
    V: dict[tuple[str, str], pd.Series] = {}
    T, M, Q, P, X = "Trend", "Momentum", "Volume", "Price structure", "Volatility"

    # Trend
    V[T, "Moving averages 50/200"] = (sign(c > s50, c < s50, s50.notna()) + sign(s50 > s200, s50 < s200, s200.notna())) / 2
    V[T, "EMA 9/21"] = clip(ratio(ema(c, 9) - ema(c, 21), a))
    st_dir, st_line = supertrend(d)
    V[T, "Supertrend"] = st_dir
    pdi, mdi, adx = dmi(d)
    V[T, "ADX / DMI"] = np.sign(pdi - mdi) * ((adx - 15) / 20).clip(0, 1)
    V[T, "Parabolic SAR"] = psar(d)
    conv, base = (h.rolling(9).max() + l.rolling(9).min()) / 2, (h.rolling(26).max() + l.rolling(26).min()) / 2
    span_a, span_b = ((conv + base) / 2).shift(26), ((h.rolling(52).max() + l.rolling(52).min()) / 2).shift(26)
    top, bot = np.maximum(span_a, span_b), np.minimum(span_a, span_b)
    V[T, "Ichimoku cloud"] = (sign(c > top, c < bot, span_b.notna()) + sign(conv > base, conv < base, base.notna())) / 2
    aroon = lambda s, f: windows(s, 26, lambda w: 25 - f(w[:, ::-1], axis=1)) / 25  # latest day wins a tie
    V[T, "Aroon"] = aroon(h, np.argmax) - aroon(l, np.argmin)
    slope = (s50 - s50.shift(20)) / 20
    V[T, "50-day trend slope"] = clip(ratio(slope * 20, 3 * a))
    V[T, "Weekly trend"] = sign((c > sma(c, 100)) & (ema(c, 50) > ema(c, 130)),
                                (c < sma(c, 100)) & (ema(c, 50) < ema(c, 130)), ema(c, 130).notna())
    hi52, lo52 = h.rolling(250, min_periods=200).max(), l.rolling(250, min_periods=200).min()
    template = pd.concat([c > s50, c > s150, c > s200, s50 > s150, s150 > s200, s200 > s200.shift(20),
                          c > 1.3 * lo52, c > 0.75 * hi52], axis=1).mean(axis=1)
    V[T, "Minervini trend template"] = (2 * template - 1).where(s200.notna() & lo52.notna())

    # Momentum
    r = rsi(c)
    uptrend = c > s200
    # In uptrends RSI 40-50 is a dip to buy; above 78 or below 30 is stretched.
    V[M, "RSI"] = clip((r - 50) / 15).where(r < 70, 1 - (r - 70) / 8).where(~((r >= 38) & (r < 50) & uptrend), 0.3).clip(-1, 1).where(r.notna())
    line, sig, hist = macd(c)
    V[M, "MACD"] = (np.sign(line - sig) + np.sign(line) + np.sign(hist - hist.shift(3))) / 3
    ll, hh = l.rolling(14).min(), h.rolling(14).max()
    k_ = (100 * ratio(c - ll, hh - ll)).rolling(3).mean()
    d_ = k_.rolling(3).mean()
    V[M, "Stochastic"] = sign((k_ > d_) & (k_ < 80), (k_ < d_) & (k_ > 20), d_.notna())
    tp = (h + l + c) / 3
    mean_dev = windows(tp, 20, lambda w: np.abs(w - w.mean(1, keepdims=True)).mean(1))
    V[M, "CCI"] = clip(ratio(tp - sma(tp, 20), 0.015 * mean_dev) / 100)
    V[M, "Williams %R"] = clip((100 * ratio(c - ll, hh - ll) - 50) / 40)
    V[M, "Rate of change (60d)"] = clip(c.pct_change(60, fill_method=None) / 0.20)
    V[M, "12-1 month momentum"] = clip((c.shift(21) / c.shift(250) - 1) / 0.40)
    V[M, "RSI divergence"] = divergence(d, r, highs, lows)
    if index_close is not None and len(index_close):
        ix = index_close.reindex(d.index).ffill()
        rel = c.pct_change(120, fill_method=None) - ix.pct_change(120, fill_method=None)
        V[M, "Relative strength vs Nifty"] = clip(rel / 0.20)

    # Volume
    obv = (np.sign(c.diff()).fillna(0) * v).cumsum()
    V[Q, "On-balance volume"] = sign(obv > ema(obv, 20), obv < ema(obv, 20), ema(obv, 20).notna())
    mfv = (ratio((c - l) - (h - c), h - l)).fillna(0) * v
    V[Q, "Chaikin money flow"] = clip(ratio(mfv.rolling(20).sum(), v.rolling(20).sum()) / 0.15)
    flow, up = tp * v, tp.diff()
    pos, neg = flow.where(up > 0, 0).rolling(14).sum(), flow.where(up < 0, 0).rolling(14).sum()
    V[Q, "Money flow index"] = clip((100 * ratio(pos, pos + neg) - 50) / 30)
    vwap = ratio((tp * v).rolling(20).sum(), v.rolling(20).sum())
    V[Q, "20-day VWAP"] = clip(ratio(c - vwap, 1.5 * a))
    rvol = ratio(v, sma(v, 20).shift())
    V[Q, "Volume surge"] = hold(sign((rvol > 1.8) & (c > c.shift()), (rvol > 1.8) & (c < c.shift()), rvol.notna()).fillna(0), 5).where(rvol.notna())

    # Price structure
    d20h, d20l = h.rolling(20).max().shift(), l.rolling(20).min().shift()
    d55h, d55l = h.rolling(55).max().shift(), l.rolling(55).min().shift()
    V[P, "Donchian / Turtle breakout"] = hold(sign(c > d20h, c < d20l, d20h.notna()).fillna(0) * 0.5
                                              + sign(c > d55h, c < d55l, d55h.notna()).fillna(0) * 0.5, 10).where(d55h.notna())
    V[P, "Swing highs & lows (Dow)"] = pd.Series(swing_structure(len(d), highs, lows), d.index)
    V[P, "52-week high proximity"] = clip(1 - (1 - c / hi52) / 0.15)
    V[P, "Candlestick patterns"], candle_names = candlesticks(d)
    V[P, "Chart patterns"], pattern_names = chart_patterns(d, highs, lows)
    pp = (h.shift().rolling(21).max() + l.shift().rolling(21).min() + c.shift()) / 3
    V[P, "Monthly pivot point"] = clip(ratio(c - pp, 2 * a))

    # Volatility
    sd = c.rolling(20).std()
    pctb = ratio(c - (s20 - 2 * sd), 4 * sd)
    V[X, "Bollinger bands"] = clip((pctb - 0.5) * 2).where(pctb <= 1.05, 0.0).where(pctb.notna())
    squeeze = (2 * sd < 1.5 * a)
    released = squeeze.shift(1, fill_value=False) & ~squeeze
    V[X, "Bollinger/Keltner squeeze"] = hold(np.sign(c - s20).where(released, 0.0).fillna(0), 8).where(sd.notna())
    mid = ema(c, 20)
    V[X, "Keltner channel"] = clip(ratio(c - mid, 2 * a))
    atr_pct = a / c
    V[X, "Volatility contraction"] = clip((1 - ratio(atr_pct, sma(atr_pct, 60))) / 0.25) * np.where(c > s50, 1, 0)

    votes = pd.DataFrame(V)
    votes.columns = pd.MultiIndex.from_tuples(votes.columns, names=["group", "method"])
    info = dict(atr=a, rsi=r, adx=adx, sma20=s20, sma50=s50, sma200=s200, supertrend=st_line,
                supertrend_dir=st_dir, highs=highs, lows=lows, hi52=hi52, lo52=lo52, rvol=rvol, d20h=d20h,
                turnover=sma(c * v, 20), names=candle_names + pattern_names)
    return votes, info


def score(votes: pd.DataFrame) -> pd.Series:
    """Blend votes into 0-100 (50 = neutral). Averaging inside a group first stops
    ten near-identical trend indicators from outvoting everything else."""
    total, weight = 0.0, 0.0
    for g, w in GROUP_WEIGHTS.items():
        m = votes[g].mean(axis=1)
        total = total + m.fillna(0) * w
        weight = weight + m.notna() * w
    s = 50 + 50 * total / weight.where(weight > 0)
    s[: MIN_BARS - 1] = np.nan
    return s

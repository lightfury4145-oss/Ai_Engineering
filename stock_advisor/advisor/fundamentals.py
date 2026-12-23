"""Company fundamentals: fetched from Yahoo Finance, scored 0-100 with reasons."""
from __future__ import annotations

import json
import logging
import math
import time
import zlib

log = logging.getLogger(__name__)
FIELDS = ("sector industry marketCap trailingPE forwardPE priceToBook pegRatio trailingPegRatio returnOnEquity "
          "returnOnAssets debtToEquity currentRatio profitMargins operatingMargins revenueGrowth earningsGrowth "
          "freeCashflow operatingCashflow netIncomeToCommon heldPercentInsiders trailingEps bookValue").split()
MAX_AGE = 7 * 86400

# metric: (label, poor, good, percent?, group). Linear between poor (0) and good (1).
RULES = {
    "returnOnEquity": ("Return on equity", .05, .20, True, "Quality"),
    "returnOnAssets": ("Return on assets", .01, .10, True, "Quality"),
    "operatingMargins": ("Operating margin", .03, .20, True, "Quality"),
    "profitMargins": ("Net profit margin", .0, .15, True, "Quality"),
    "cashConversion": ("Operating cash / net profit", .3, 1.0, False, "Quality"),
    "revenueGrowth": ("Sales growth (yoy)", .0, .15, True, "Growth"),
    "earningsGrowth": ("Profit growth (yoy)", .0, .20, True, "Growth"),
    "debtToEquity": ("Debt / equity", 1.5, .3, False, "Safety"),
    "currentRatio": ("Current ratio", .8, 1.8, False, "Safety"),
    "trailingPE": ("P/E", 60, 15, False, "Value"),
    "priceToBook": ("Price / book", 10, 2, False, "Value"),
    "peg": ("PEG", 3, 1, False, "Value"),
    "grahamRatio": ("Price / Graham number", 3, 1, False, "Value"),
}
WEIGHTS = {"Quality": .35, "Growth": .25, "Safety": .20, "Value": .20}
NOT_FOR_BANKS = {"debtToEquity", "currentRatio", "cashConversion", "returnOnAssets", "operatingMargins"}


def number(x):
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) else None


def pe_conflict(f):
    """(P/E from company totals, P/E per share) when Yahoo contradicts itself, else None.
    Usual cause: earnings per share not adjusted after a split, or a changed share count."""
    cap, profit, pe = (number(f.get(k)) for k in ("marketCap", "netIncomeToCommon", "trailingPE"))
    if cap and profit and profit > 0 and pe and pe > 0 and not 0.75 < cap / profit / pe < 1.33:
        return cap / profit, pe
    return None


def score_fundamentals(raw, price=None):
    """Returns None when there is too little data to judge fairly."""
    f = {k: number(v) for k, v in raw.items()}
    if f.get("debtToEquity") is not None:
        f["debtToEquity"] /= 100  # Yahoo reports it as a percentage
    f["peg"] = f.get("trailingPegRatio") or f.get("pegRatio")
    ni, cfo, eps, bv = (f.get(k) for k in ("netIncomeToCommon", "operatingCashflow", "trailingEps", "bookValue"))
    if ni and ni > 0 and cfo is not None:
        f["cashConversion"] = cfo / ni
    conflict = pe_conflict(f)
    if conflict:
        f["trailingPE"], f["peg"] = max(conflict), None  # take the less flattering figure
    elif price and eps and bv and eps > 0 and bv > 0:
        f["grahamRatio"] = price / math.sqrt(22.5 * eps * bv)
    bank = "financ" in str(raw.get("sector", "")).lower()

    items, groups = [], {}
    for key, (label, poor, good, pct, group) in RULES.items():
        x = f.get(key)
        if x is None or (bank and key in NOT_FOR_BANKS) or (key in ("peg", "trailingPE", "priceToBook") and x <= 0):
            continue
        s = min(1.0, max(0.0, (x - poor) / (good - poor)))
        groups.setdefault(group, []).append(s)
        items.append(dict(name=label, group=group, score=round(100 * s),
                          value=f"{x:.1%}" if pct else f"{x:.2f}"))
    if eps is not None and eps <= 0:
        groups.setdefault("Value", []).append(0.0)
        items.append(dict(name="Earnings per share", group="Value", score=0, value=f"{eps:.2f} (loss-making)"))
    if len(items) < 4 or len(groups) < 2:
        return None
    w = sum(WEIGHTS[g] for g in groups)
    total = sum(WEIGHTS[g] * sum(v) / len(v) for g, v in groups.items()) / w
    return dict(score=round(100 * total, 1), items=items, sector=raw.get("sector") or "",
                industry=raw.get("industry") or "", market_cap=f.get("marketCap"))


def fetch_raw(symbols, store, progress, demo=False):
    """Raw figures per symbol, cached for a week. Missing data is never guessed."""
    out, todo, now = {}, [], time.time()
    if demo:
        return {s: _demo(s) for s in symbols}
    with store.db() as c:
        cache = {s: (at, body) for s, at, body in c.execute("SELECT * FROM fundamentals")}
    for s in symbols:
        if s in cache and now - cache[s][0] < MAX_AGE:
            out[s] = json.loads(cache[s][1])
        else:
            todo.append(s)
    if not todo:
        return out
    import yfinance as yf
    failures, queue, tried = 0, list(todo), set()
    while queue:
        s = queue.pop(0)
        progress(len(todo) - len(queue) - 1, len(todo), s)
        try:
            info = yf.Ticker(f"{s}.NS").info or {}
        except Exception as e:  # yfinance raises many unrelated types
            log.warning("fundamentals %s: %s", s, type(e).__name__)
            info = {}
        raw = {k: info[k] for k in FIELDS if info.get(k) is not None}
        if len(raw) >= 4:
            failures, out[s] = 0, raw
            with store.db() as c:
                c.execute("REPLACE INTO fundamentals VALUES(?,?,?)", (s, now, json.dumps(raw)))
            time.sleep(0.4)
            continue
        # A refusal looks the same as an empty answer, so try once more after the others.
        failures += 1
        if s not in tried:
            tried.add(s)
            queue.append(s)
        if failures >= 8:
            log.warning("Yahoo stopped answering; the rest are marked as having no fundamentals")
            break
        time.sleep(min(2 * failures, 8))
    return out


def _demo(symbol):
    import random
    g = random.Random(zlib.crc32(symbol.encode()))
    u = g.uniform
    return dict(sector=g.choice(["Technology", "Healthcare", "Industrials", "Financial Services"]),
                industry="Made up", marketCap=u(1e10, 1e12), trailingPE=u(8, 70), priceToBook=u(1, 12),
                returnOnEquity=u(0, .3), debtToEquity=u(0, 200), currentRatio=u(.6, 2.5), profitMargins=u(-.02, .2),
                operatingMargins=u(0, .3), revenueGrowth=u(-.1, .3), earningsGrowth=u(-.2, .4))

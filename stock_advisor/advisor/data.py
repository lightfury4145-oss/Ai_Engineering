"""Price sources. Each yields completed daily candles, adjusted for splits.

kite : Kite Connect paid plan, one request per stock (about 3 per second)
yahoo: free, works with Kite's free Personal plan or no Kite app at all
demo : random made-up companies, for trying the app offline
"""
from __future__ import annotations

import logging
import re
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from .kite import KiteError

log = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")
COLS = ["open", "high", "low", "close", "volume"]
YEARS = 5
NIFTY = "NIFTY 50"
# Series suffixes Kite appends for bonds, SME, trade-to-trade etc. Real names such as
# BAJAJ-AUTO have longer suffixes and are kept.
OTHER_SERIES = re.compile(r"-[A-Z0-9]{2}$")
FUNDS = re.compile(r"\bETF\b|BEES\b|\bFUND\b|AMC\s*-|MUTUAL|LIQUID|\bGOLD\b.*\bSILVER\b", re.I)


def last_session(now=None):
    """Most recent weekday whose trading has finished (16:00 IST allows for settling)."""
    now = now or datetime.now(IST)
    d = now.date() if now.time() >= time(16) else now.date() - timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def clean(d, session):
    """Drop unfinished, duplicate and broken candles."""
    d = d[COLS].apply(pd.to_numeric, errors="coerce")
    idx = pd.DatetimeIndex(d.index)
    d.index = (idx.tz_localize(None) if idx.tz else idx).normalize()
    d = d[~d.index.duplicated(keep="last")].sort_index()
    d = d[d.index <= pd.Timestamp(session)]
    d = d.dropna(subset=["open", "high", "low", "close"]).fillna({"volume": 0})
    d = d[(d[["open", "high", "low", "close"]] > 0).all(axis=1)]
    d["high"] = d[["open", "high", "low", "close"]].max(axis=1)
    d["low"] = d[["open", "high", "low", "close"]].min(axis=1)
    return d


def equities(rows):
    """Keep ordinary NSE shares from Kite's instrument list."""
    out = {}
    for r in rows:
        s, name = r["tradingsymbol"], r.get("name", "")
        if r.get("segment") == "NSE" and r.get("instrument_type") == "EQ" and name \
                and not OTHER_SERIES.search(s) and not FUNDS.search(name) and not FUNDS.search(s) \
                and not s.endswith(("ETF", "BEES", "INAV")):
            out[s] = dict(symbol=s, name=name.title(), token=int(r["instrument_token"]),
                          tick=float(r.get("tick_size") or 0.05) or 0.05)
    return out


class KiteSource:
    name = "kite"

    def __init__(self, kite, store):
        self.kite, self.store = kite, store

    def universe(self):
        rows = self.kite.instruments()
        u = equities(rows)
        ix = next((r for r in rows if r["tradingsymbol"] == NIFTY and r["segment"] == "INDICES"), None)
        self.index_token = int(ix["instrument_token"]) if ix else 256265
        return u

    def _download(self, token, session, start):
        rows = self.kite.daily(token, start, session)
        return clean(pd.DataFrame(rows, columns=["date"] + COLS).set_index("date")
                     .pipe(lambda x: x.set_axis(pd.to_datetime([str(i)[:10] for i in x.index]))), session)

    def update(self, items, session, progress):
        have, full_start = self.store.fetched(self.name), session - timedelta(days=int(YEARS * 365.25))
        todo = [(s, t) for s, t in [(NIFTY, self.index_token)] + [(s, i["token"]) for s, i in items.items()]
                if have.get(s) != str(session)]
        for n, (sym, token) in enumerate(todo):
            progress(n, len(todo), sym)
            try:
                old = self.store.candles(self.name, sym) if sym in have else pd.DataFrame()
                new = None
                if len(old) > 15:
                    tail = self._download(token, session, old.index[-10].date())
                    both = old.index.intersection(tail.index)
                    # A split or bonus rescales history: then the overlap disagrees and we refetch it all.
                    if len(both) and np.allclose(old.close[both], tail.close[both], rtol=0.002):
                        new = pd.concat([old[~old.index.isin(tail.index)], tail])
                if new is None:
                    new = self._download(token, session, full_start)
                self.store.replace_candles(self.name, sym, new, str(session))
            except KiteError as e:
                if e.login_needed or e.kind == "PermissionException":
                    raise
                log.warning("%s: %s", sym, e)


class YahooSource:
    name = "yahoo"

    def __init__(self, kite, store):
        self.kite, self.store = kite, store

    def universe(self):
        return equities(self.kite.instruments())  # Kite's instrument list is a public file

    def update(self, items, session, progress):
        import yfinance as yf
        have = self.store.fetched(self.name)
        todo = [s for s in [NIFTY, *items] if have.get(s) != str(session)]
        empty_run = 0
        for n in range(0, len(todo), 50):
            batch = todo[n:n + 50]
            progress(n, len(todo), batch[0])
            tick = {("^NSEI" if s == NIFTY else f"{s}.NS"): s for s in batch}
            raw = yf.download(list(tick), period=f"{YEARS}y", interval="1d", auto_adjust=False,
                              group_by="ticker", progress=False, threads=8)
            got = 0
            for t, s in tick.items():
                if raw is None or raw.empty or t not in raw.columns.get_level_values(0):
                    continue
                d = clean(raw[t].rename(columns=str.lower), session)
                if len(d):
                    self.store.replace_candles(self.name, s, d, str(session))
                    got += 1
            empty_run = 0 if got else empty_run + 1
            if empty_run == 3:
                raise RuntimeError("Yahoo Finance stopped answering (usually a rate limit). "
                                   "Wait a while and scan again; finished stocks are kept.")


class DemoSource:
    name = "demo"
    COUNT = 60

    def __init__(self, kite, store):
        self.store = store

    def universe(self):
        return {f"DEMO{i:03d}": dict(symbol=f"DEMO{i:03d}", name=f"Made-up Company {i}", token=i, tick=0.05)
                for i in range(1, self.COUNT + 1)}

    def update(self, items, session, progress):
        dates = pd.bdate_range(end=session, periods=YEARS * 250)
        market = np.random.default_rng(1).normal(0.0004, 0.008, len(dates))
        for i, s in enumerate([NIFTY, *items]):
            progress(i, len(items) + 1, s)
            self.store.replace_candles(self.name, s, clean(synthetic(dates, i, market), session), str(session))


def synthetic(dates, seed, market=None):
    g, n = np.random.default_rng(1000 + seed), len(dates)
    market = np.zeros(n) if market is None else market
    if seed == 0:
        r = market
    else:
        regime = np.repeat(g.normal(0.0002, 0.0018, n // 60 + 1), 60)[:n]
        r = market + regime + g.normal(0, g.uniform(0.010, 0.022), n)
    c = g.uniform(80, 2500) * np.exp(np.cumsum(r))
    o = np.r_[c[0], c[:-1]] * (1 + g.normal(0, 0.003, n))
    spread = np.abs(g.normal(0, 0.007, (2, n)))
    v = np.maximum(1000, g.uniform(2e5, 3e6) * np.exp(g.normal(0, 0.4, n) + 12 * np.abs(r)))
    return pd.DataFrame(dict(open=o, high=np.maximum(o, c) * (1 + spread[0]),
                             low=np.minimum(o, c) * (1 - spread[1]), close=c, volume=v.round()), index=dates)


SOURCES = {"kite": KiteSource, "yahoo": YahooSource, "demo": DemoSource}

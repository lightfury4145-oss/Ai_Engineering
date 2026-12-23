"""Scans the market, turns scores into advice, and tracks how past advice worked out."""
from __future__ import annotations

import json
import logging
import math
import threading
import traceback
from datetime import datetime

import numpy as np

from . import backtest as bt, research
from .data import IST, NIFTY, SOURCES, last_session
from .fundamentals import fetch_raw, score_fundamentals
from .kite import KiteError
from .methods import MIN_BARS, analyse, macd, score
from .plan import BUY_SCORE, MIN_RR, build_plan, levels, simulate
from .watch import Watch

log = logging.getLogger(__name__)
MIN_PRICE, MIN_TURNOVER = 20, 2e7   # skip penny stocks and anything trading under Rs 2 crore a day
FUND_SHORTLIST = 200                # best technical scores that get a fundamentals check
MIN_FUND = 45                       # below this a chart-based BUY is downgraded
TECH_W, FUND_W = 0.65, 0.35


def num(x, nd=2):
    x = float(x) if x is not None else math.nan
    return round(x, nd) if math.isfinite(x) else None


def advise(tech, plan, fund, regime_ok, liquid):
    """The one place that decides BUY / WATCH / HOLD / AVOID. Returns (action, reason)."""
    need = BUY_SCORE if regime_ok else BUY_SCORE + 5
    if tech is None:
        return "NO DATA", "Not enough price history"
    if tech <= 35:
        return "AVOID", "Most methods are bearish; sell or stay out"
    if tech < need:
        if tech >= BUY_SCORE:
            return "WATCH", "Nifty is below its 200-day average, so a higher score is needed"
        return "NEUTRAL", "The methods disagree; no edge either way"
    if not liquid:
        return "WATCH", "Strong chart, but too thinly traded or low-priced to exit safely"
    if plan is None:
        return "WATCH", "Strong chart, but no sensible stop and target"
    if plan.rr < MIN_RR:
        return "WATCH", f"Strong chart, but resistance is too close (reward is only {plan.rr}x the risk)"
    if fund is not None and fund < MIN_FUND:
        return "WATCH", "Strong chart, but weak fundamentals"
    if fund is None:
        return "WATCH", "Strong chart, but its fundamentals could not be checked; scan again later"
    return ("STRONG BUY", "Chart and fundamentals both strong") if tech >= 72 and fund >= 60 else \
        ("BUY", "Chart is strong and fundamentals pass")


def advise_holding(tech, d, info, plan):
    """Advice for a share already owned: (action, reason, stop, target)."""
    c, a = float(d.close.iloc[-1]), float(info["atr"].iloc[-1])
    chandelier = float(d.high.tail(22).max()) - 3 * a
    sup, res = levels(d, info, len(d) - 1)
    support = next((x["price"] - .5 * a for x in sup if x["touches"] >= 2 and c - x["price"] < 4 * a), -math.inf)
    stop = min(max(chandelier, support), c - 0.5 * a)
    target = next((x["price"] for x in res if x["touches"] >= 2 and x["price"] > c + 0.3 * a), c + 3 * a)
    if tech <= 35:
        r = ("SELL", "Most methods have turned bearish")
    elif c < chandelier and tech < 50:
        r = ("SELL", "Fell through its trailing stop and the trend is weakening")
    elif float(info["rsi"].iloc[-1]) > 75 and target - c < 1.5 * a:
        r = ("BOOK PART PROFIT", "Overbought and close to resistance")
    else:
        r = ("HOLD", "No sell signal; exit if it closes below the stop")
    return (*r, num(stop), num(target))


class Engine:
    def __init__(self, store, kite, source=lambda: "yahoo"):
        self.store, self.kite = store, kite
        self.watch = Watch(store, kite, source)
        self.lock = threading.Lock()
        self.job = dict(running=False, kind="", text="", done=0, total=0, error="")

    # --- background jobs ---
    def start(self, kind, fn, *args):
        with self.lock:
            if self.job["running"]:
                return False
            self.job = dict(running=True, kind=kind, text="Starting", done=0, total=0, error="")

        def run():
            error = ""
            try:
                fn(*args)
            except KiteError as e:
                error = ("Kite login has expired. Log in again, then rescan." if e.login_needed else
                         "This Kite app has no historical data (that needs the paid Connect plan). "
                         "Switch the price source to Yahoo in Settings." if e.kind == "PermissionException"
                         else f"Kite: {e}")
            except Exception as e:
                log.error(traceback.format_exc())
                error = f"{type(e).__name__}: {e}"
            self.job = dict(self.job, running=False, error=error)
        threading.Thread(target=run, daemon=True).start()
        return True

    def say(self, label):
        def progress(done, total, what=""):
            self.job = dict(self.job, text=f"{label} {what}".strip(), done=done, total=total)
        return progress

    # --- scan ---
    def scan(self, source, holdings=()):
        src, session = SOURCES[source](self.kite, self.store), last_session()
        self.say("Reading the stock list")(0, 0)
        universe = src.universe()
        if not universe:
            raise RuntimeError("The NSE stock list came back empty")
        src.update(universe, session, self.say("Downloading prices:"))

        index = self.store.candles(source, NIFTY)
        index_close = index.close if len(index) else None
        regime_ok = bool(len(index) < 200 or index.close.iloc[-1] >= index.close.tail(200).mean())
        rows, progress = [], self.say("Running every method on")
        newest = None
        for n, (sym, item) in enumerate(universe.items()):
            progress(n, len(universe), sym)
            d = self.store.candles(source, sym)
            if len(d) < MIN_BARS:
                continue
            newest = max(newest or d.index[-1], d.index[-1])
            votes, info = analyse(d, index_close)
            tech = num(score(votes).iloc[-1], 1)
            plan = build_plan(d, info, len(d) - 1, item["tick"])
            c = float(d.close.iloc[-1])
            rows.append(dict(
                symbol=sym, name=item["name"], date=f"{d.index[-1]:%Y-%m-%d}", close=num(c),
                change=num(100 * (c / d.close.iloc[-2] - 1)), tech=tech,
                liquid=bool(c >= MIN_PRICE and (info["turnover"].iloc[-1] or 0) >= MIN_TURNOVER),
                turnover=num(info["turnover"].iloc[-1], 0), rsi=num(info["rsi"].iloc[-1], 1),
                adx=num(info["adx"].iloc[-1], 1), _plan=plan, plan=plan.dict() if plan else None,
                patterns=info["names"], holding=advise_holding(tech, d, info, plan) if tech is not None else None))
        # Suspended or delisted names have stale candles: never advise on them.
        rows = [r for r in rows if newest is not None and (newest - np.datetime64(r["date"])).days <= 5]

        held = set(holdings)
        ranked = sorted((r for r in rows if r["liquid"] and r["tech"] is not None), key=lambda r: -r["tech"])
        # Everything that would be a BUY if its fundamentals are good goes first, in case the source starts refusing.
        maybe = [r["symbol"] for r in ranked if advise(r["tech"], r["_plan"], 100, regime_ok, True)[0] in ("BUY", "STRONG BUY")]
        wanted = list(dict.fromkeys([*maybe, *sorted(held & {r["symbol"] for r in rows}),
                                     *(r["symbol"] for r in ranked[:FUND_SHORTLIST])]))
        raw = fetch_raw(wanted, self.store, self.say("Checking fundamentals:"), demo=source == "demo")
        for r in rows:
            f = score_fundamentals(raw[r["symbol"]], r["close"]) if r["symbol"] in raw else None
            r["industry"] = raw.get(r["symbol"], {}).get("industry") or ""
            r["mcap"] = num(raw.get(r["symbol"], {}).get("marketCap"), 0)
            r["fund"], r["sector"] = (f["score"], f["sector"]) if f else (None, "")
            r["action"], r["reason"] = advise(r["tech"], r.pop("_plan"), r["fund"], regime_ok, r["liquid"])
            r["overall"] = None if r["tech"] is None else num(
                TECH_W * r["tech"] + FUND_W * r["fund"] if f else r["tech"] * TECH_W + 50 * FUND_W, 1)
        order = {"STRONG BUY": 0, "BUY": 1, "WATCH": 2, "NEUTRAL": 3, "AVOID": 4, "NO DATA": 5}
        rows.sort(key=lambda r: (order[r["action"]], -(r["overall"] or 0)))
        previous = self.store.blob("scan") or {}
        if previous.get("source") == source:
            self.watch.advice_changes({r["symbol"]: r["action"] for r in previous["rows"]},
                                      {r["symbol"]: r["action"] for r in rows}, held | set(self.watch.symbols()))
        # Every recommendation comes with its company research ready.
        buys = [r["symbol"] for r in rows if "BUY" in r["action"]]
        for n, sym in enumerate(buys):
            self.say("Researching")(n, len(buys), sym)
            research.fetch(sym, self.store, source == "demo")
        self.store.set_blob("scan", dict(source=source, at=datetime.now(IST).strftime("%d %b %Y, %H:%M IST"),
                                         session=f"{newest:%Y-%m-%d}" if newest is not None else str(session),
                                         regime_ok=regime_ok, universe=len(universe), rows=rows))
        with self.store.db() as c:
            # First suggestion wins: re-scanning must never rewrite the track record.
            c.executemany("INSERT OR IGNORE INTO suggestions VALUES(?,?,?,?,?)",
                          [(source, r["symbol"], r["date"], r["close"], json.dumps(r["plan"]))
                           for r in rows if r["action"] in ("BUY", "STRONG BUY")])

    # --- one stock in full ---
    def detail(self, sym):
        scan = self.store.blob("scan") or {}
        row = next((r for r in scan.get("rows", []) if r["symbol"] == sym), None)
        if not row:
            return None
        d = self.store.candles(scan["source"], sym)
        ix = self.store.candles(scan["source"], NIFTY)
        votes, info = analyse(d, ix.close if len(ix) else None)
        last = votes.iloc[-1]
        sup, res = levels(d, info, len(d) - 1)
        raw = {}
        if scan["source"] == "demo":
            raw = fetch_raw([sym], self.store, None, demo=True)[sym]
        else:
            with self.store.db() as c:
                r = c.execute("SELECT body FROM fundamentals WHERE symbol=?", (sym,)).fetchone()
            raw = json.loads(r[0]) if r else {}
        t = d.tail(1000)
        profile = research.fetch(sym, self.store, scan["source"] == "demo")
        forecast = self.store.blob("forecast") or {}
        fresh = (forecast.get("source"), forecast.get("session")) == (scan["source"], scan["session"])
        c = d.close
        mid, sd = info["sma20"], c.rolling(20).std()
        line, sig, hist = macd(c)
        draw = {"sma20": mid, "sma50": info["sma50"], "sma200": info["sma200"], "bb_up": mid + 2 * sd, "bb_low": mid - 2 * sd,
                "supertrend": info["supertrend"], "rsi": info["rsi"], "macd": line, "signal": sig, "hist": hist}
        return dict(row=row, profile=profile, history=research.price_history(c),
                    risks=research.risks(raw, profile, row, d, info), peers=research.peers(row, scan["rows"]),
                    forecast=forecast["p"].get(sym) if fresh else None, watched=sym in self.watch.symbols(),
                    indicators={k: [num(x) for x in s.reindex(t.index)] for k, s in draw.items()},
                    votes=[dict(group=g, method=m, vote=num(v)) for (g, m), v in last.items()],
                    groups={g: num(votes[g].iloc[-1].mean()) for g in votes.columns.levels[0]},
                    supports=[dict(x, price=num(x["price"])) for x in sup[:6]],
                    resistances=[dict(x, price=num(x["price"])) for x in res[:6]],
                    fundamentals=score_fundamentals(raw, row["close"]) if raw else None,
                    candles=[[f"{i:%Y-%m-%d}", *map(num, r)] for i, r in
                             zip(t.index, t[["open", "high", "low", "close", "volume"]].to_numpy())])

    # --- how earlier suggestions did ---
    def track_record(self, source):
        with self.store.db() as c:
            saved = c.execute("SELECT symbol,date,close,body FROM suggestions WHERE src=? ORDER BY date", (source,)).fetchall()
        out, cache, busy_until = [], {}, {}
        for sym, day, close, body in saved:
            if day <= busy_until.get(sym, ""):
                continue  # same idea repeated while the first one is still running
            d = cache.setdefault(sym, self.store.candles(source, sym))
            plan = json.loads(body)
            if np.datetime64(day) not in d.index:
                # Never drop a suggestion silently: that would flatter the record.
                out.append(dict(symbol=sym, date=day, setup=plan["setup"], entry=plan["entry"], stop=plan["stop"],
                                target=plan["target"], status="Cannot be judged: split, demerger or trading halt",
                                bought=None, exited=None, ret=None))
                continue
            i = d.index.get_loc(np.datetime64(day))
            k = float(d.close.iloc[i]) / close  # rescales old prices after a split or bonus
            r = simulate(*(d[x].to_numpy() for x in ("open", "high", "low", "close")), i + 1,
                         plan["entry"] * k, plan["stop"] * k, plan["target"] * k)
            when = lambda j: f"{d.index[j]:%Y-%m-%d}"
            end = min(i + 5, len(d) - 1) if r["status"] == "Expired" else r.get("exit_bar", len(d) - 1)
            busy_until[sym] = when(end)
            out.append(dict(symbol=sym, date=day, setup=plan["setup"], entry=num(plan["entry"] * k),
                            stop=num(plan["stop"] * k), target=num(plan["target"] * k), status=r["status"],
                            bought=when(r["buy_bar"]) if "buy_bar" in r else None,
                            exited=when(r["exit_bar"]) if "exit_bar" in r else None,
                            ret=num(100 * r["ret"]) if "ret" in r else None))
        return out[::-1]

    def backtest(self, source):
        syms = [s for s in self.store.fetched(source) if s != NIFTY]
        if not syms:
            raise RuntimeError("Run a scan first: the backtest uses the downloaded prices")
        result, forecast = bt.run(self.store, source, syms, self.say("Testing on history:"), MIN_PRICE, MIN_TURNOVER)
        self.store.set_blob("forecast", dict(source=source, session=(self.store.blob("scan") or {}).get("session"), p=forecast))
        self.store.set_blob("backtest", dict(result, source=source, at=datetime.now(IST).strftime("%d %b %Y, %H:%M IST")))

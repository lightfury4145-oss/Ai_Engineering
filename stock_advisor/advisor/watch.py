"""Watchlist, alerts and live prices. Alerts only notify; they never act."""
from __future__ import annotations

import logging
import math
import threading
from datetime import datetime, time

from .data import IST
from .kite import KiteError

log = logging.getLogger(__name__)
EVERY = 60       # seconds between price checks
YAHOO_BUYS = 5   # Yahoo refuses heavy use, so the whole buy list is refreshed every 5th check


def market_open(now=None):
    now = now or datetime.now(IST)
    return now.weekday() < 5 and time(9, 15) <= now.time() <= time(15, 31)


def live_prices(source, kite, store, symbols):
    """Latest price per symbol. Missing symbols are simply absent."""
    symbols = sorted(set(symbols))
    if not symbols:
        return {}
    if source == "kite":
        return kite.ltp(symbols)
    if source == "yahoo":
        import yfinance as yf
        raw = yf.download([f"{s}.NS" for s in symbols], period="5d", interval="1d", auto_adjust=False,
                          group_by="ticker", progress=False, threads=4)
        out = {}
        for s in symbols:
            if raw is not None and not raw.empty and f"{s}.NS" in raw.columns.get_level_values(0):
                c = raw[f"{s}.NS"]["Close"].dropna()
                if len(c):
                    out[s] = round(float(c.iloc[-1]), 2)
        return out
    return {s: round(float(d.close.iloc[-1]), 2) for s in symbols if len(d := store.candles(source, s))}


class Watch:
    def __init__(self, store, kite, source):
        """source: function returning the chosen price source."""
        self.store, self.kite, self.source = store, kite, source
        self.prices, self.checked, self.problem = {}, "", ""
        self.lock = threading.Lock()

    # --- watchlist ---
    def symbols(self):
        with self.store.db() as c:
            return [r[0] for r in c.execute("SELECT symbol FROM watchlist ORDER BY symbol")]

    def set(self, symbol, on):
        with self.store.db() as c:
            c.execute("INSERT OR IGNORE INTO watchlist VALUES(?)" if on else "DELETE FROM watchlist WHERE symbol=?", (symbol,))

    # --- alerts ---
    def alerts(self):
        with self.store.db() as c:
            return [dict(zip(("id", "symbol", "kind", "price", "note", "fired"), r)) for r in
                    c.execute("SELECT id,symbol,kind,price,note,fired FROM alerts ORDER BY fired IS NOT NULL, id DESC LIMIT 200")]

    def add(self, symbol, kind, price, note=""):
        price = float(price)
        if kind not in ("above", "below") or not math.isfinite(price) or price <= 0:
            raise ValueError("An alert needs a price above zero")
        with self.store.db() as c:
            c.execute("INSERT INTO alerts(symbol,kind,price,note) VALUES(?,?,?,?)", (symbol, kind, price, str(note)[:120]))

    def remove(self, alert_id):
        with self.store.db() as c:
            c.execute("DELETE FROM alerts WHERE id=?", (int(alert_id),))

    # --- events shown as notifications ---
    def event(self, symbol, text):
        with self.store.db() as c:
            c.execute("INSERT INTO events(at,symbol,text) VALUES(?,?,?)",
                      (datetime.now(IST).strftime("%d %b, %H:%M"), symbol, text))

    def events(self):
        with self.store.db() as c:
            return [dict(zip(("id", "at", "symbol", "text"), r)) for r in
                    c.execute("SELECT id,at,symbol,text FROM events WHERE seen=0 ORDER BY id DESC LIMIT 50")]

    def seen(self):
        with self.store.db() as c:
            c.execute("UPDATE events SET seen=1")

    def advice_changes(self, before, after, symbols):
        for s in symbols:
            a, b = before.get(s), after.get(s)
            if a and b and a != b:
                self.event(s, f"Advice changed from {a} to {b}")

    # --- price checks ---
    def buys(self):
        scan = self.store.blob("scan") or {}
        return [r["symbol"] for r in scan.get("rows", []) if "BUY" in r["action"]] if scan.get("source") == self.source() else []

    def check(self, buys=True):
        """Fetch prices for everything watched (and the buy list) and fire alerts whose level was reached."""
        with self.lock:
            open_ = [a for a in self.alerts() if not a["fired"]]
            try:
                now = datetime.now(IST).strftime("%d %b, %H:%M")
                fresh = live_prices(self.source(), self.kite, self.store,
                                    self.symbols() + [a["symbol"] for a in open_] + (self.buys() if buys else []))
                self.prices = self.prices | {s: dict(price=p, at=now) for s, p in fresh.items()}
                self.problem = ""
            except KiteError as e:
                self.problem = "Log in to Kite again: price alerts are paused." if e.login_needed else f"Alerts paused. Kite: {e}"
                return
            except Exception as e:  # yfinance raises many unrelated types
                self.problem = f"Alerts paused: prices could not be fetched ({type(e).__name__})"
                return
            self.checked = now
            for a in open_:
                p = fresh.get(a["symbol"])
                if p is None or not (p >= a["price"] if a["kind"] == "above" else p <= a["price"]):
                    continue
                with self.store.db() as c:
                    c.execute("UPDATE alerts SET fired=? WHERE id=?", (now, a["id"]))
                verb = "rose to" if a["kind"] == "above" else "fell to"
                self.event(a["symbol"], f"{verb} ₹{p:,.2f} (alert at ₹{a['price']:,.2f})" + (f". {a['note']}" if a["note"] else ""))

    def run_forever(self):
        def loop():
            n = 0
            while True:
                if market_open():
                    try:
                        self.check(buys=self.source() == "kite" or n % YAHOO_BUYS == 0)
                        n += 1
                    except Exception:
                        log.exception("price check failed")
                threading.Event().wait(EVERY)
        threading.Thread(target=loop, daemon=True).start()

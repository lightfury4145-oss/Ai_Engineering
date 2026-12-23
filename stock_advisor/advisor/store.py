"""Local storage: private settings files and a SQLite cache. Nothing leaves this machine."""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

import pandas as pd

SCHEMA = """
CREATE TABLE IF NOT EXISTS candles(src TEXT, symbol TEXT, date TEXT, open REAL, high REAL, low REAL,
  close REAL, volume REAL, PRIMARY KEY(src, symbol, date)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS fetched(src TEXT, symbol TEXT, session TEXT, PRIMARY KEY(src, symbol));
CREATE TABLE IF NOT EXISTS fundamentals(symbol TEXT PRIMARY KEY, at REAL, body TEXT);
CREATE TABLE IF NOT EXISTS blobs(name TEXT PRIMARY KEY, body TEXT);
CREATE TABLE IF NOT EXISTS suggestions(src TEXT, symbol TEXT, date TEXT, close REAL, body TEXT,
  PRIMARY KEY(src, symbol, date));
CREATE TABLE IF NOT EXISTS watchlist(symbol TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS alerts(id INTEGER PRIMARY KEY, symbol TEXT, kind TEXT, price REAL, note TEXT, fired TEXT);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, at TEXT, symbol TEXT, text TEXT, seen INTEGER DEFAULT 0);
"""


def after_last_break(d):
    """Only the history that is comparable with today's price.

    Free data has unadjusted splits and demergers, and years-long holes where a share
    was not traded. An average across such a break means nothing, so drop what precedes
    it. NSE limits most shares to 20% a day, so these overnight jumps are not trading.
    """
    if len(d) < 2:
        return d
    jump = d.open / d.close.shift() - 1
    hole = d.index.to_series().diff().dt.days > 30
    bad = ((jump < -0.30) | (jump > 0.40) | hole).to_numpy().nonzero()[0]
    return d.iloc[bad[-1]:] if len(bad) else d


class Store:
    def __init__(self, folder):
        self.dir = Path(folder)
        self.dir.mkdir(parents=True, exist_ok=True)
        os.chmod(self.dir, 0o700)
        with self.db() as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript(SCHEMA)

    @contextmanager
    def db(self):
        c = sqlite3.connect(self.dir / "cache.db", timeout=30)
        try:
            with c:
                yield c
        finally:
            c.close()

    # --- private json files (API secret, daily access token) ---
    def read_private(self, name):
        try:
            return json.loads((self.dir / f"{name}.json").read_text())
        except (OSError, ValueError):
            return {}

    def write_private(self, name, body):
        tmp = self.dir / f"{name}.tmp"
        tmp.unlink(missing_ok=True)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(body, f)
        os.replace(tmp, self.dir / f"{name}.json")

    # --- blobs ---
    def blob(self, name, default=None):
        with self.db() as c:
            r = c.execute("SELECT body FROM blobs WHERE name=?", (name,)).fetchone()
        return json.loads(r[0]) if r else default

    def set_blob(self, name, body):
        text = json.dumps(body, allow_nan=False)
        with self.db() as c:
            c.execute("REPLACE INTO blobs VALUES(?,?)", (name, text))

    # --- candles ---
    def candles(self, src, symbol):
        with self.db() as c:
            d = pd.read_sql_query("SELECT date,open,high,low,close,volume FROM candles WHERE src=? AND symbol=? "
                                  "ORDER BY date", c, params=(src, symbol))
        d["date"] = pd.to_datetime(d["date"])
        return after_last_break(d.set_index("date"))

    def replace_candles(self, src, symbol, d, session):
        rows = [(src, symbol, f"{t:%Y-%m-%d}", *map(float, r)) for t, r in
                zip(d.index, d[["open", "high", "low", "close", "volume"]].to_numpy())]
        with self.db() as c:
            c.execute("DELETE FROM candles WHERE src=? AND symbol=?", (src, symbol))
            c.executemany("INSERT INTO candles VALUES(?,?,?,?,?,?,?,?)", rows)
            c.execute("REPLACE INTO fetched VALUES(?,?,?)", (src, symbol, session))

    def fetched(self, src):
        with self.db() as c:
            return dict(c.execute("SELECT symbol, session FROM fetched WHERE src=?", (src,)))

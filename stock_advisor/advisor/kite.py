"""Read-only Kite Connect client.

This deliberately does not use the official SDK, which can place orders. Requests
go through `_get`, which only accepts the paths in READ_ONLY. The single POST in
this file is the login token exchange. There is no order code anywhere in the app.
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
import threading
import time
from urllib.parse import quote, urlencode

import requests

API, LOGIN = "https://api.kite.trade", "https://kite.zerodha.com/connect/login"
READ_ONLY = re.compile(
    r"/(user/profile|portfolio/holdings|portfolio/positions|instruments/NSE"
    r"|instruments/historical/\d+/day|quote/ltp)")


class KiteError(Exception):
    def __init__(self, message, kind=""):
        super().__init__(message)
        self.kind = kind

    @property
    def login_needed(self): return self.kind == "TokenException"


class RateLimiter:
    def __init__(self, per_second):
        self.gap, self.next, self.lock = 1 / per_second, 0.0, threading.Lock()

    def wait(self):
        with self.lock:
            now = time.monotonic()
            at = max(now, self.next)
            self.next = at + self.gap
        time.sleep(at - now)


class ReadOnlyKite:
    def __init__(self, api_key="", access_token="", session=None):
        self.api_key, self.access_token = api_key, access_token
        self.http = session or requests.Session()
        self.limit = RateLimiter(2.8)  # Kite's historical limit is 3 per second

    def login_url(self, state):
        return f"{LOGIN}?v=3&api_key={quote(self.api_key)}&redirect_params={quote(urlencode({'state': state}))}"

    def _headers(self):
        h = {"X-Kite-Version": "3"}
        if self.access_token:
            h["Authorization"] = f"token {self.api_key}:{self.access_token}"
        return h

    def _check(self, r):
        try:
            body = r.json()
        except ValueError:
            raise KiteError(f"Kite returned an unexpected reply (HTTP {r.status_code})") from None
        if r.status_code >= 400 or body.get("status") == "error":
            raise KiteError(body.get("message", f"HTTP {r.status_code}"), body.get("error_type", ""))
        return body["data"]

    def _get(self, path, params=None, raw=False):
        if not READ_ONLY.fullmatch(path):
            raise PermissionError(f"Blocked: {path} is not on the read-only list")
        for attempt in range(4):
            self.limit.wait()
            try:
                r = self.http.get(API + path, params=params, headers=self._headers(), timeout=20)
            except requests.RequestException as e:
                if attempt == 3:
                    raise KiteError(f"Could not reach Kite ({type(e).__name__})") from None
                time.sleep(2 ** attempt)
                continue
            if r.status_code in (429, 502, 503, 504) and attempt < 3:
                time.sleep(2 ** attempt)
                continue
            return r.text if raw and r.ok else self._check(r)

    def exchange_token(self, request_token, api_secret):
        checksum = hashlib.sha256((self.api_key + request_token + api_secret).encode()).hexdigest()
        try:
            r = self.http.post(API + "/session/token", headers={"X-Kite-Version": "3"}, timeout=20,
                               data=dict(api_key=self.api_key, request_token=request_token, checksum=checksum))
        except requests.RequestException as e:
            raise KiteError(f"Could not reach Kite ({type(e).__name__})") from None
        data = self._check(r)
        self.access_token = data["access_token"]
        return data

    def profile(self): return self._get("/user/profile")
    def holdings(self): return self._get("/portfolio/holdings")
    def positions(self): return self._get("/portfolio/positions")

    def instruments(self):
        return list(csv.DictReader(io.StringIO(self._get("/instruments/NSE", raw=True))))

    def ltp(self, symbols):
        out = {}
        for n in range(0, len(symbols), 500):
            data = self._get("/quote/ltp", {"i": [f"NSE:{s}" for s in symbols[n:n + 500]]})
            out |= {k.split(":", 1)[1]: float(v["last_price"]) for k, v in data.items()}
        return out

    def daily(self, token, start, end):
        data = self._get(f"/instruments/historical/{int(token)}/day",
                         {"from": f"{start:%Y-%m-%d} 00:00:00", "to": f"{end:%Y-%m-%d} 23:59:59"})
        return [row[:6] for row in data["candles"]]

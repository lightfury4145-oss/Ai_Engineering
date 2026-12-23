"""Local web app. Run `python app.py`, then open http://127.0.0.1:5000"""
from __future__ import annotations

import hmac
import logging
import os
import secrets
import threading
import webbrowser
from pathlib import Path

from flask import Flask, abort, jsonify, redirect, render_template, request

from advisor.data import SOURCES
from advisor.engine import Engine
from advisor.kite import KiteError, ReadOnlyKite
from advisor.store import Store

PORT = 5000
ROOT = Path(__file__).parent


def create_app(folder=ROOT / "data", kite=None):
    app = Flask(__name__)
    app.json.sort_keys = False
    store = Store(folder)
    session, conf = store.read_private("session"), store.read_private("config")
    kite = kite or ReadOnlyKite(conf.get("api_key", ""), session.get("access_token", ""))
    engine = Engine(store, kite)
    app.engine = engine
    pending = {"state": None}

    def config():
        return {"source": "yahoo", **store.read_private("config")}

    @app.before_request
    def local_only():
        # Stops other websites open in the same browser from driving this app.
        if request.host.split(":")[0] not in ("127.0.0.1", "localhost"):
            abort(403)
        if request.method == "POST" and request.headers.get("X-Advisor") != "1":
            abort(403)

    @app.after_request
    def headers(r):
        r.headers["Content-Security-Policy"] = ("default-src 'self'; script-src 'self' 'unsafe-inline'; "
                                                "style-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
        r.headers["Referrer-Policy"] = "no-referrer"
        r.headers["Cache-Control"] = "no-store"
        return r

    @app.errorhandler(KiteError)
    def kite_error(e):
        if e.login_needed:
            logout()
        return jsonify(error="Your Kite login has expired. Please log in again." if e.login_needed else str(e)), 502

    def logout():
        kite.access_token = ""
        store.write_private("session", {})

    @app.get("/")
    def home():
        return render_template("index.html")

    @app.get("/api/status")
    def status():
        c = config()
        return jsonify(job=engine.job, source=c["source"], has_key=bool(c.get("api_key") and c.get("api_secret")),
                       api_key=c.get("api_key", ""), logged_in=bool(kite.access_token),
                       user=store.read_private("session").get("user_name", ""))

    @app.post("/api/settings")
    def settings():
        b, c = request.get_json(), config()
        if b.get("source") not in SOURCES:
            return jsonify(error="Unknown price source"), 400
        key, secret = str(b.get("api_key", "")).strip(), str(b.get("api_secret", "")).strip()
        if key != c.get("api_key", ""):
            logout()
            c["api_secret"] = ""  # a secret belongs to one key
        c.update(source=b["source"], api_key=key)
        if secret:
            c["api_secret"] = secret
        store.write_private("config", c)
        kite.api_key = key
        return jsonify(ok=True)

    @app.get("/login")
    def login():
        if not config().get("api_secret"):
            return redirect("/#settings")
        pending["state"] = secrets.token_urlsafe(24)
        return redirect(kite.login_url(pending["state"]))

    @app.get("/callback")
    def callback():
        want, pending["state"] = pending["state"], None
        if not want or not hmac.compare_digest(want, request.args.get("state", "")):
            return "This login link is not one this app started. Go back and press Log in again.", 400
        token = request.args.get("request_token")
        if request.args.get("status") != "success" or not token:
            return redirect("/#settings")
        data = kite.exchange_token(token, config()["api_secret"])
        store.write_private("session", dict(access_token=data["access_token"], user_name=data.get("user_name", "")))
        return redirect("/#holdings")

    @app.post("/api/logout")
    def do_logout():
        logout()
        return jsonify(ok=True)

    @app.post("/api/scan")
    def scan():
        source, held = config()["source"], []
        if source == "kite" and not kite.access_token:
            return jsonify(error="Log in to Kite first, or choose Yahoo in Settings."), 400
        if kite.access_token:
            try:
                held = [h["tradingsymbol"] for h in kite.holdings()]
            except KiteError:
                if source == "kite":
                    raise
        if not engine.start("scan", engine.scan, source, held):
            return jsonify(error="Something is already running"), 409
        return jsonify(ok=True)

    @app.post("/api/backtest")
    def backtest():
        if not engine.start("backtest", engine.backtest, config()["source"]):
            return jsonify(error="Something is already running"), 409
        return jsonify(ok=True)

    @app.get("/api/results")
    def results():
        scan_ = store.blob("scan")
        return jsonify(scan=scan_, backtest=store.blob("backtest"),
                       track=engine.track_record(scan_["source"]) if scan_ else [])

    @app.get("/api/stock/<path:symbol>")
    def stock(symbol):
        d = engine.detail(symbol)
        return jsonify(d) if d else (jsonify(error="Not in the last scan"), 404)

    @app.get("/api/holdings")
    def holdings():
        if not kite.access_token:
            return jsonify(error="Log in to Kite to see your holdings."), 401
        scan_ = store.blob("scan") or {}
        # Never pair real holdings with made-up demo analysis.
        known = {} if scan_.get("source") == "demo" else {r["symbol"]: r for r in scan_.get("rows", [])}
        out = []
        for h in kite.holdings():
            qty = h.get("quantity", 0) + h.get("t1_quantity", 0)
            if not qty:
                continue
            avg, ltp, r = h["average_price"], h["last_price"], known.get(h["tradingsymbol"])
            a = r and r["holding"]
            out.append(dict(symbol=h["tradingsymbol"], qty=qty, avg=avg, ltp=ltp, value=round(qty * ltp, 2),
                            pnl=round(qty * (ltp - avg), 2), pnl_pct=round(100 * (ltp / avg - 1), 2) if avg else None,
                            tech=r and r["tech"], fund=r and r["fund"], action=a[0] if a else None,
                            reason=a[1] if a else "Not analysed in the last scan (ETF, bond, new listing, or no scan yet)",
                            stop=a[2] if a else None, target=a[3] if a else None))
            if a and a[2] and ltp < a[2]:
                out[-1].update(action="SELL", reason="Price is now below the stop from the last scan")
        return jsonify(sorted(out, key=lambda x: -x["value"]))

    return app


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    if not os.environ.get("NO_BROWSER"):
        threading.Timer(1.2, webbrowser.open, [f"http://127.0.0.1:{PORT}"]).start()
    print(f"Stock advisor running at http://127.0.0.1:{PORT}  (Ctrl+C to stop)")
    create_app().run(host="127.0.0.1", port=PORT, threaded=True)

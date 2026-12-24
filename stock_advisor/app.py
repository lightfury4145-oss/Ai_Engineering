"""Local web app. Run `python app.py`, then open http://127.0.0.1:5000"""
from __future__ import annotations

import hmac
import json
import logging
import os
import secrets
import sys
from pathlib import Path

from flask import Flask, Response, abort, jsonify, redirect, render_template, request, stream_with_context

from advisor import ai as ai_mod
from advisor.ai import SUGGESTED, AIError, LocalAI
from advisor.data import SOURCES
from advisor.engine import Engine
from advisor.kite import KiteError, ReadOnlyKite
from advisor.store import Store
from advisor.watch import market_open

PORT = 8765
ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))


def data_folder():
    """Next to the code when run from source; the user's own app folder when installed."""
    if not getattr(sys, "frozen", False):
        return ROOT / "data"
    if sys.platform == "win32":
        return Path(os.environ["LOCALAPPDATA"]) / "StockAdvisor"
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/StockAdvisor"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "stock-advisor"


def create_app(folder=None, kite=None, ai=None):
    app = Flask(__name__, root_path=str(ROOT))
    app.json.sort_keys = False
    store, ai = Store(folder or data_folder()), ai or LocalAI()
    session, conf = store.read_private("session"), store.read_private("config")
    kite = kite or ReadOnlyKite(conf.get("api_key", ""), session.get("access_token", ""))
    pending = {"state": None}

    def config():
        return {"source": "yahoo", "model": SUGGESTED, **store.read_private("config")}

    engine = Engine(store, kite, lambda: config()["source"])
    watch = engine.watch
    app.engine = engine

    @app.before_request
    def local_only():
        # Stops other websites open in the same browser from driving this app.
        if request.host.split(":")[0] not in ("127.0.0.1", "localhost"):
            abort(403)
        if request.method == "POST" and request.headers.get("X-Advisor") != "1":
            abort(403)

    @app.after_request
    def headers(r):
        r.headers["Content-Security-Policy"] = ("default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                                                "form-action 'self' https://kite.zerodha.com; frame-ancestors 'none'")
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
                       user=store.read_private("session").get("user_name", ""), model=c["model"],
                       events=watch.events(), prices=watch.prices, checked=watch.checked, problem=watch.problem, open=market_open())

    @app.post("/api/settings")
    def settings():
        b, c = request.get_json(), config()
        if b.get("source") not in SOURCES:
            return jsonify(error="Unknown price source"), 400
        key, secret = str(b.get("api_key", "")).strip(), str(b.get("api_secret", "")).strip()
        if key != c.get("api_key", ""):
            logout()
            c["api_secret"] = ""  # a secret belongs to one key
        if b["source"] != c["source"]:
            watch.prices, watch.checked = {}, ""
        c.update(source=b["source"], api_key=key)
        if b.get("model"):
            c["model"] = str(b["model"]).strip()[:80]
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
        if not request.args.get("request_token"):
            return redirect("/")  # back from Kite's own order page, or the login was cancelled
        want, pending["state"] = pending["state"], None
        if not want or not hmac.compare_digest(want, request.args.get("state", "")):
            return "This login link is not one this app started. Go back and press Log in again.", 400
        token = request.args.get("request_token")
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

    # --- watchlist and alerts ---
    @app.get("/api/watch")
    def get_watch():
        return jsonify(symbols=watch.symbols(), alerts=watch.alerts())

    def known(symbol):
        return any(r["symbol"] == symbol for r in (store.blob("scan") or {}).get("rows", []))

    @app.post("/api/watch")
    def set_watch():
        b = request.get_json()
        if b.get("on") and not known(b.get("symbol")):
            return jsonify(error="That stock was not in the last scan"), 400
        watch.set(b["symbol"], bool(b.get("on")))
        return jsonify(ok=True)

    @app.post("/api/alerts")
    def set_alert():
        b = request.get_json()
        if b.get("remove"):
            watch.remove(b["remove"])
        elif not known(b.get("symbol")):
            return jsonify(error="That stock was not in the last scan"), 400
        else:
            try:
                watch.add(b["symbol"], b.get("kind"), b.get("price") or 0, b.get("note", ""))
            except (ValueError, TypeError):
                return jsonify(error="An alert needs a price above zero"), 400
        return jsonify(ok=True)

    @app.post("/api/check")
    def check_now():
        watch.check()
        return jsonify(ok=True)

    @app.post("/api/seen")
    def seen():
        watch.seen()
        return jsonify(ok=True)

    # --- local AI ---
    @app.get("/api/ai")
    def ai_status():
        return jsonify(models=ai.models(), model=config()["model"], suggested=SUGGESTED)

    @app.post("/api/ai/pull")
    def ai_pull():
        name = str(request.get_json().get("model", ""))
        if not engine.start("model", ai.pull, name, engine.say(f"Downloading AI model {name}:")):
            return jsonify(error="Something is already running"), 409
        return jsonify(ok=True)

    @app.post("/api/ai/ask")
    def ai_ask():
        b = request.get_json()
        d = engine.detail(str(b.get("symbol", "")))
        if not d:
            return jsonify(error="Not in the last scan"), 404
        bt = store.blob("backtest") or {}
        text = ai_mod.facts(d, bt.get("verdict") if bt.get("source") == (store.blob("scan") or {}).get("source") else "not run yet")
        msgs = ai_mod.messages(text, b.get("question"), b.get("history") or [])
        given = text + " " + str(b.get("question") or "")

        def lines():
            answer = ""
            try:
                for part in ai.stream(config()["model"], msgs):
                    answer += part
                    yield json.dumps(dict(t=part)) + "\n"
                yield json.dumps(dict(done=True, unsupported=ai_mod.unsupported_numbers(answer, given))) + "\n"
            except AIError as e:
                yield json.dumps(dict(error=str(e))) + "\n"
        return Response(stream_with_context(lines()), mimetype="application/x-ndjson")

    @app.get("/api/holdings")
    def holdings():
        if not kite.access_token:
            return jsonify(error="Log in to Kite to see your holdings."), 401
        scan_ = store.blob("scan") or {}
        # Never pair real holdings with made-up demo analysis.
        analysed = {} if scan_.get("source") == "demo" else {r["symbol"]: r for r in scan_.get("rows", [])}
        out = []
        for h in kite.holdings():
            qty = h.get("quantity", 0) + h.get("t1_quantity", 0)
            if not qty:
                continue
            avg, ltp, r = h["average_price"], h["last_price"], analysed.get(h["tradingsymbol"])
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

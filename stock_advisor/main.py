"""Starts the desktop app: a local server plus a window. `--browser` uses your browser instead."""
from __future__ import annotations

import logging
import socket
import sys
import threading
import time
import webbrowser

import requests
from werkzeug.serving import make_server

from app import PORT, create_app

URL = f"http://127.0.0.1:{PORT}"


def already_running():
    s = requests.Session()
    s.trust_env = False
    try:
        return "source" in s.get(URL + "/api/status", timeout=2).json()
    except (requests.RequestException, ValueError):
        return False


def show(browser):
    if not browser:
        try:
            import webview
            webview.create_window("Stock advisor", URL, width=1280, height=860, min_size=(420, 600))
            webview.start(private_mode=False)
            return
        except Exception as e:  # no web view on this computer: fall back to the browser
            print(f"No app window available ({type(e).__name__}); using your browser.")
    webbrowser.open(URL)
    print(f"Stock advisor is running at {URL}. Press Ctrl+C to stop.")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass


def main():
    logging.basicConfig(level=logging.WARNING)
    if "--self-test" in sys.argv:
        return self_test()
    if already_running():
        return show("--browser" in sys.argv)
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", PORT)) == 0:
            sys.exit(f"Another program is using port {PORT}. Close it and try again.")
    app = create_app()
    server = make_server("127.0.0.1", PORT, app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    app.engine.watch.run_forever()
    show("--browser" in sys.argv)
    server.shutdown()


def self_test():
    """Proves a packaged build works: demo scan, backtest, model and page, in a throwaway folder."""
    import tempfile
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        app = create_app(folder)
        app.engine.scan("demo")
        app.engine.backtest("demo")
        c = app.test_client()
        assert c.get("/").status_code == 200 and c.get("/static/app.js").status_code == 200
        assert c.get("/static/lightweight-charts.js").status_code == 200
        assert len(c.get("/api/stock/DEMO001").get_json()["candles"]) == 1000
        assert app.engine.store.blob("backtest")["model"]["folds"]
        import curl_cffi, webview, yfinance  # noqa: F401  (proves they were packaged)
    print("Self-test passed")


if __name__ == "__main__":
    main()

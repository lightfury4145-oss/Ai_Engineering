import inspect
import json
import os
import sys
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
import advisor.kite as kite_mod
from advisor import ai, backtest as bt, fundamentals, methods as m, model, plan as pl, research, watch
from advisor.data import IST, KiteSource, clean, equities, last_session, synthetic
from advisor.engine import advise
from advisor.fundamentals import score_fundamentals
from advisor.kite import KiteError, ReadOnlyKite
from advisor.store import Store, after_last_break
from app import create_app

DATES = pd.bdate_range("2021-01-01", periods=700)


@pytest.fixture(scope="module")
def d(): return synthetic(DATES, 3)


# ---- methods ----
@pytest.mark.parametrize("cut", [260, 401, 555])
def test_no_method_looks_into_the_future(d, cut):
    ix = synthetic(DATES, 0).close
    full, _ = m.analyse(d, ix)
    part, _ = m.analyse(d.iloc[:cut], ix.iloc[:cut])
    pd.testing.assert_frame_equal(full.iloc[:cut], part, check_freq=False)


@pytest.mark.parametrize("i", [300, 450, 600])
def test_plan_does_not_look_into_the_future(d, i):
    a = pl.build_plan(d, m.analyse(d)[1], i)
    cut = d.iloc[:i + 1]
    assert a == pl.build_plan(cut, m.analyse(cut)[1], i)


def test_votes_and_scores_in_range():
    for seed in range(1, 8):
        v, _ = m.analyse(synthetic(DATES, seed))
        assert np.nanmax(v) <= 1 + 1e-9 and np.nanmin(v) >= -1 - 1e-9
        assert not np.isinf(v.to_numpy(float)).any()
        s = m.score(v).dropna()
        assert s.between(0, 100).all()


def test_score_follows_the_trend():
    def path(drift):
        x = synthetic(DATES, 5)
        k = np.exp(np.arange(len(x)) * drift) / (x.close / x.close.iloc[0])
        return x.assign(**{c: x[c] * k for c in ("open", "high", "low", "close")})
    up, down = (m.score(m.analyse(path(g))[0]).iloc[-1] for g in (.002, -.002))
    assert up > 65 and down < 35


def test_flat_stock_does_not_crash():
    f = pd.DataFrame(dict(open=100., high=100., low=100., close=100., volume=0.), index=DATES)
    v, info = m.analyse(f)
    assert not np.isinf(v.to_numpy(float)).any()
    assert pl.build_plan(f, info, len(f) - 1) is None


def test_rsi_matches_wilder(d):
    # Reference: Wilder's own recipe, seeded with a simple average, written independently.
    diff = np.diff(d.close.to_numpy())
    g, l = diff[:14].clip(0).mean(), (-diff[:14]).clip(0).mean()
    for x in diff[14:]:
        g, l = (g * 13 + max(x, 0)) / 14, (l * 13 + max(-x, 0)) / 14
    assert m.rsi(d.close).iloc[-1] == pytest.approx(100 - 100 / (1 + g / l), abs=1e-6)
    assert m.rsi(pd.Series(np.arange(1., 40))).iloc[-1] == 100


# ---- plan ----
def test_plan_geometry():
    n = 0
    for seed in range(1, 12):
        x = synthetic(DATES, seed)
        _, info = m.analyse(x)
        for i in range(250, 700, 45):
            p = pl.build_plan(x, info, i)
            if p:
                n += 1
                assert 0 < p.stop < p.entry < p.target < p.target2
                assert p.entry <= x.close.iloc[i] + .05
    assert n > 60


def sim(bars, **k):
    o, h, l, c = map(np.array, zip(*bars))
    return pl.simulate(o, h, l, c, 0, 100., 95., 110., **k)


def test_simulate_outcomes():
    ok = (100., 101., 99., 100.)
    assert sim([(103., 104., 102., 103.)] * 5)["status"] == "Expired"
    assert sim([(103., 104., 102., 103.)] * 2)["status"] == "Waiting for entry"
    r = sim([ok, (105., 111., 104., 110.)])
    assert r["status"] == "Target hit" and r["ret"] == pytest.approx(.10 - pl.COST)
    assert sim([ok, (100., 112., 94., 100.)])["status"] == "Stopped out"      # both hit: assume the worst
    assert sim([ok, (90., 92., 88., 91.)])["exit"] == 90                       # gap through the stop
    assert sim([(100., 112., 99., 111.)])["status"] == "Open"                  # no target credit on entry day
    assert sim([ok] * 10, max_hold=5)["status"] == "Time exit"


def test_backtest_trades_do_not_overlap(d):
    t = bt.trades_for(d, None, None)
    assert t and all(a["exit"] < b["buy"] for a, b in zip(t, t[1:]))


def test_backtest_finds_no_edge_in_random_prices():
    """On pure noise, results before costs must be about zero and no edge may be claimed."""
    dates, sub = pd.bdate_range("2021-01-01", periods=1000), 26
    def walk(seed):
        g = np.random.default_rng([7, seed])
        steps = g.normal(0, .015 / sub ** .5, (len(dates), sub))
        p = 100 * np.exp((steps - .015 ** 2 / 2 / sub).cumsum().reshape(steps.shape))
        return pd.DataFrame(dict(open=p[:, 0], high=p.max(1), low=p.min(1), close=p[:, -1],
                                 volume=1e6 * np.exp(g.normal(0, .4, len(dates)))), index=dates)
    class Fake:
        def candles(self, src, sym): return walk(0 if sym == "NIFTY 50" else int(sym))
    r, _ = bt.run(Fake(), "x", [str(i) for i in range(1, 61)], lambda *a: None)
    lo, hi = r["excess_ci"]
    assert lo - .15 < -100 * pl.COST < hi + .15
    assert "Beat" not in r["verdict"]


def test_prediction_model_claims_no_skill_on_noise():
    g = np.random.default_rng(5)
    cal = pd.bdate_range("2021-01-01", periods=1200)
    t = np.repeat(np.arange(0, 1200, 5), 60)
    rows = pd.DataFrame({f"f{i}": g.normal(size=len(t)) for i in range(8)})
    rows = rows.assign(score=g.normal(size=len(t)), fwd=g.normal(0, .08, len(t)), t=t, symbol=np.tile(np.arange(60), 240))
    r, _, _ = model.evaluate(rows, cal)
    assert not r["skilled"] and abs(r["accuracy"] - 50) < 2 and len(r["folds"]) >= 5
    # ... and it does find a real signal when one is planted.
    rows["fwd"] += .02 * rows.f0
    assert model.evaluate(rows, cal)[0]["skilled"]


def test_model_training_never_overlaps_its_test_period(monkeypatch):
    g, seen = np.random.default_rng(1), []
    cal = pd.bdate_range("2021-01-01", periods=1000)
    t = np.repeat(np.arange(0, 1000, 5), 40)
    rows = pd.DataFrame(dict(f=t.astype(float), score=g.normal(size=len(t)), fwd=g.normal(size=len(t)), t=t, symbol="A"))
    class Spy:
        def fit(self, x, y): self.last = x.f.max(); return self
        def predict_proba(self, x):
            seen.append((self.last, x.f.min()))
            return np.full((len(x), 2), .5) + g.normal(0, .01, (len(x), 2))
    monkeypatch.setattr(model, "_new", Spy)
    model.evaluate(rows, cal)
    assert seen and all(last + model.HORIZON + 1 < first for last, first in seen)


def test_portfolio_accounting():
    days = pd.bdate_range("2024-01-01", periods=6)
    px = pd.DataFrame(dict(A=[100, 100, 110, 120, 120, 120.], B=[50, 50, 40, 40, 40, 40.]), index=days)
    t = pd.DataFrame([dict(symbol="A", buy=days[1], exit=days[3], fill=100., ret=.2, score=80.),
                      dict(symbol="B", buy=days[1], exit=days[2], fill=50., ret=-.2, score=70.)])
    eq, n = bt.portfolio(t, px, slots=2)
    assert n == 2
    np.testing.assert_allclose(eq, [1, 1 + .05 - .10, 1 + .10 - .10, 1, 1])
    assert bt.portfolio(t, px, slots=1)[1] == 1
    assert bt.curve_stats(pd.Series([1, 1.2, .9, 1.]))["drawdown"] == -25


# ---- local AI ----
def test_ai_only_talks_to_this_computer():
    for bad in ("https://api.example.com", "http://10.0.0.5:11434", "http://127.0.0.1.evil.com:80", "http://127.0.0.1:1@evil.com"):
        with pytest.raises(ValueError):
            ai.LocalAI(bad)
    a = ai.LocalAI()
    a.http.get = lambda *k, **w: type("R", (), {"json": lambda s: dict(models=[
        dict(name="qwen3:4b"), dict(name="big:120b-cloud"), dict(name="x:1", remote_host="https://ollama.com")])})()
    assert a.models() == ["qwen3:4b"]
    with pytest.raises(ai.AIError):
        a.pull("big:120b-cloud", None)


def test_reasoning_is_kept_out_of_answers():
    class Reply:
        def __init__(self, body): self.body = body
        def json(self): return self.body
        def iter_lines(self): return [json.dumps(x).encode() for x in self.body]
        def __enter__(self): return self
        def __exit__(self, *a): pass
    a, sent = ai.LocalAI(), []
    a.models = lambda: ["m"]
    def post(url, json, **k):
        if url.endswith("/show"):
            return Reply(dict(capabilities=["completion", "thinking"]))
        sent.append(json)
        return Reply([dict(message=dict(thinking="secret", content="")), dict(message=dict(content="Hi")), dict(message=dict(content=""), done_reason="length")])
    a.http.post = post
    text = "".join(a.stream("m", []))
    assert sent[0]["think"] is True and "secret" not in text and text.startswith("Hi") and "cut off" in text


def test_invented_numbers_are_flagged():
    facts = "Close ₹1,234.50, score 71.6, P/E 17.51, 50-day average, sales growth 11.2%"
    assert ai.unsupported_numbers("1. Close is ₹1,234.50 with P/E 17.5.\n2. Growth 11.2%, score 72, 50-day", facts) == []
    assert ai.unsupported_numbers("It will reach ₹1,500 with 95% certainty", facts) == ["1,500", "95"]


def test_ai_answers_stream_and_stay_grounded(tmp_path):
    class Fake:
        def models(self): return ["m"]
        def stream(self, model, msgs):
            assert "FACTS" in msgs[0]["content"] and "tools" not in msgs[0]
            assert "average_price" not in str(msgs)
            yield "Target is ₹"
            yield "987654"
    app = create_app(tmp_path, FakeKite(), Fake())
    app.engine.scan("demo")
    c, hd = app.test_client(), {"X-Advisor": "1"}
    before = c.get("/api/results").get_json()["scan"]
    r = c.post("/api/ai/ask", json=dict(symbol="DEMO001", question="Buy?"), headers=hd)
    out = [json.loads(x) for x in r.text.splitlines()]
    assert out[-1] == dict(done=True, unsupported=["987654"])
    assert c.get("/api/results").get_json()["scan"] == before   # AI text changes no advice


# ---- alerts ----
def test_alerts_fire_once(web):
    app, c, hd = web
    app.engine.scan("demo")
    c.post("/api/settings", json=dict(source="demo", api_key=""), headers=hd)
    p = app.engine.store.blob("scan")["rows"][0]
    for kind, k in (("above", .9), ("below", .9), ("above", 1.1)):
        assert c.post("/api/alerts", json=dict(symbol=p["symbol"], kind=kind, price=p["close"] * k), headers=hd).status_code == 200
    assert c.post("/api/alerts", json=dict(symbol=p["symbol"], kind="above", price="nan"), headers=hd).status_code == 400
    assert c.post("/api/alerts", json=dict(symbol="NOPE", kind="above", price=1), headers=hd).status_code == 400
    c.post("/api/check", json={}, headers=hd)
    c.post("/api/check", json={}, headers=hd)
    assert len(c.get("/api/status").get_json()["events"]) == 1
    c.post("/api/seen", json={}, headers=hd)
    assert c.get("/api/status").get_json()["events"] == []


def test_buy_list_gets_live_prices(web, monkeypatch):
    app, c, hd = web
    app.engine.scan("demo")
    c.post("/api/settings", json=dict(source="demo", api_key=""), headers=hd)
    w, asked = app.engine.watch, []
    monkeypatch.setattr(watch, "live_prices", lambda src, k, s, syms: asked.append(set(syms)) or {x: 12.5 for x in syms})
    w.set("DEMO001", True)
    w.check(buys=False)
    assert asked[-1] == {"DEMO001"}
    w.check()
    assert w.buys() and asked[-1] == {"DEMO001", *w.buys()}
    assert c.get("/api/status").get_json()["prices"][w.buys()[0]]["price"] == 12.5
    c.post("/api/settings", json=dict(source="yahoo", api_key=""), headers=hd)
    assert c.get("/api/status").get_json()["prices"] == {} and w.buys() == []   # never mix sources


def test_advice_change_is_reported(web):
    w = web[0].engine.watch
    w.advice_changes(dict(A="BUY", B="BUY"), dict(A="AVOID", B="BUY"), ["A", "B", "C"])
    assert [e["symbol"] for e in w.events()] == ["A"]


def test_risks_come_from_figures(d):
    _, info = m.analyse(d)
    r = " ".join(research.risks(dict(trailingEps=-2, debtToEquity=250, revenueGrowth=-.1, sector="Technology"), {}, dict(liquid=True), d, info))
    assert "Loss-making" in r and "2.5 times" in r and "Sales are shrinking" in r
    assert "debt" not in " ".join(research.risks(dict(trailingEps=2, debtToEquity=900, sector="Financial Services"), {}, dict(liquid=True), d, info)).lower()


# ---- advice ----
def test_advice_gates():
    good = pl.Plan("x", 100, 95, 110, 115, 2.0, "")
    poor = pl.Plan("x", 100, 95, 104, 115, .8, "")
    assert advise(80, good, 70, True, True)[0] == "STRONG BUY"
    assert advise(68, good, 50, True, True)[0] == "BUY"
    assert advise(68, good, 50, False, True)[0] == "WATCH"
    assert advise(80, poor, 70, True, True)[0] == "WATCH"
    assert advise(80, good, 20, True, True)[0] == "WATCH"
    assert advise(80, good, 70, True, False)[0] == "WATCH"
    assert advise(80, good, None, True, True)[0] == "WATCH"   # never a BUY on an unchecked company
    assert advise(30, good, 90, True, True)[0] == "AVOID"


def test_fundamentals():
    good = dict(sector="Technology", returnOnEquity=.3, profitMargins=.2, revenueGrowth=.2, debtToEquity=10, trailingPE=14, priceToBook=2)
    bad = dict(sector="Technology", returnOnEquity=.01, profitMargins=-.1, revenueGrowth=-.2, debtToEquity=300, trailingEps=-4)
    assert score_fundamentals(good)["score"] > 90 and score_fundamentals(bad)["score"] < 10
    assert score_fundamentals({"trailingPE": 10}) is None
    bank = score_fundamentals(dict(good, sector="Financial Services", debtToEquity=900))
    assert "Debt / equity" not in [i["name"] for i in bank["items"]]
    assert score_fundamentals(dict(good, trailingPE="Infinity", priceToBook=float("nan")))["score"] > 80


def test_conflicting_pe_uses_the_less_flattering_figure(d):
    raw = dict(sector="Industrials", returnOnEquity=.1, profitMargins=.1, revenueGrowth=.1, trailingPE=34.9, priceToBook=7, marketCap=2.02e11, netIncomeToCommon=1.64e9)
    pe = next(i for i in score_fundamentals(raw)["items"] if i["name"] == "P/E")
    assert pe["value"] == "123.17"
    assert "disagree" in " ".join(research.risks(raw, {}, dict(liquid=True), d, m.analyse(d)[1]))
    assert "disagree" not in " ".join(research.risks(dict(raw, trailingPE=120), {}, dict(liquid=True), d, m.analyse(d)[1]))


def test_refused_fundamentals_are_retried(tmp_path, monkeypatch):
    import yfinance as yf
    calls = []
    class Ticker:
        def __init__(self, s): self.s = s
        @property
        def info(self):
            calls.append(self.s)
            if self.s == "A.NS" and calls.count("A.NS") == 1:
                raise RuntimeError("429")
            return dict(sector="x", trailingPE=10, priceToBook=1, returnOnEquity=.2)
    monkeypatch.setattr(yf, "Ticker", Ticker)
    monkeypatch.setattr(fundamentals.time, "sleep", lambda s: None)
    out = fundamentals.fetch_raw(["A", "B"], Store(tmp_path), lambda *a: None)
    assert set(out) == {"A", "B"} and calls == ["A.NS", "B.NS", "A.NS"]


def test_aroon_uses_latest_day_on_ties():
    x = synthetic(DATES, 4)
    x[["open", "high", "low", "close"]] = 100.0
    x.iloc[-20, 1] = x.iloc[-3, 1] = 110.0
    x.iloc[-10, 2] = 90.0
    v = m.analyse(x)[0].droplevel(0, axis=1)["Aroon"].iloc[-1]
    assert v == pytest.approx((23 - 16) / 25)


# ---- data ----
def test_last_session():
    t = lambda *a: datetime(*a, tzinfo=IST)
    assert last_session(t(2026, 12, 23, 11)) == date(2026, 12, 22)
    assert last_session(t(2026, 12, 23, 17)) == date(2026, 12, 23)
    assert last_session(t(2026, 12, 21, 9)) == date(2026, 12, 18)


def test_clean_drops_unfinished_and_bad(d):
    x = pd.concat([d.tail(5), d.tail(1)])
    x.iloc[0, 3] = 0
    out = clean(x, DATES[-2].date())
    assert len(out) == 3 and out.index[-1] == DATES[-2]


def row(s, name="Some Company Ltd", token="1", **k):
    return dict(tradingsymbol=s, name=name, instrument_token=token, segment="NSE", instrument_type="EQ", tick_size="0.05") | k


def test_equities_filter():
    u = equities([row("INFY"), row("BAJAJ-AUTO"), row("M&M"), row("NIFTYBEES", "Nippon Nifty BeES"), row("X-SM"), row("7GS-GS"),
                  row("GOLDETF", "x"), row("HEALTHCARE", "MIRAEAMC - HEALTHCARE"), row("SBIMID150", "SBIAMC-SBIMID150"), row("HDFCAMC", "HDFC AMC"), row("NIFTY 50", segment="INDICES")])
    assert list(u) == ["INFY", "BAJAJ-AUTO", "M&M", "HDFCAMC"]


def test_history_before_a_break_is_ignored(d):
    split = d.copy()
    split.iloc[:400, :4] *= 5                                   # unadjusted 1:5 split at bar 400
    assert after_last_break(split).index[0] == d.index[400]
    hole = d.drop(d.index[200:300])                             # months without trading
    assert after_last_break(hole).index[0] == d.index[300]
    crash = d.copy()
    crash.iloc[500, 3] *= .7                                    # a real crash during the day is kept
    crash.iloc[500, 2] = crash.iloc[500, 3]
    crash.iloc[501:, :4] *= .7
    assert len(after_last_break(crash)) == len(d) == len(after_last_break(d))


def test_split_triggers_full_refetch(tmp_path, d):
    class Fake:
        k, calls = 1.0, []
        def daily(self, token, start, end):
            self.calls.append(start)
            x = d[(d.index >= pd.Timestamp(start)) & (d.index <= pd.Timestamp(end))]
            return [[f"{t:%Y-%m-%d}T00:00:00+0530", *(np.array(r[:4]) * self.k), r[4]] for t, r in zip(x.index, x.to_numpy())]
    kite, store = Fake(), Store(tmp_path)
    src = KiteSource(kite, store)
    src.index_token = 0
    item, quiet = {"A": dict(token=1)}, lambda *a: None
    src.update(item, DATES[-5].date(), quiet)
    kite.calls.clear()
    src.update(item, DATES[-3].date(), quiet)
    assert len(kite.calls) == 2                      # one short top-up each for index and stock
    kite.k, _ = .5, kite.calls.clear()
    src.update(item, DATES[-1].date(), quiet)
    assert len(kite.calls) == 4                      # overlap disagreed, so all history was refetched
    got = store.candles("kite", "A")
    np.testing.assert_allclose(got.close, d.close * .5)


# ---- read-only guarantee ----
def test_client_cannot_trade():
    k = ReadOnlyKite("k", "t")
    for p in ("/orders", "/orders/regular", "/connect/basket", "/gtt/triggers", "/portfolio/holdings/authorise", "/instruments/NSE/../../orders", "/user/profile\n"):
        with pytest.raises(PermissionError):
            k._get(p)
    src = inspect.getsource(kite_mod)
    assert src.count("http.post") == 1 and "http.put" not in src and "http.delete" not in src
    code = "".join(p.read_text() for p in Path(kite_mod.__file__).parents[1].glob("**/*.py") if "tests" not in p.parts)
    assert "/orders" not in code and "place_order" not in code and "kiteconnect" not in code


# ---- web app ----
class FakeKite(ReadOnlyKite):
    def exchange_token(self, rt, secret):
        assert (rt, secret) == ("RT", "sec")
        self.access_token = "tok"
        return dict(access_token="tok", user_name="Test")

    def holdings(self):
        return [dict(tradingsymbol="DEMO001", quantity=5, t1_quantity=5, average_price=100, last_price=110)]


@pytest.fixture()
def web(tmp_path):
    app = create_app(tmp_path, FakeKite())
    return app, app.test_client(), {"X-Advisor": "1"}


def test_web_guards_and_login(web, tmp_path):
    app, c, hd = web
    assert c.post("/api/scan", json={}).status_code == 403
    assert c.get("/", headers={"Host": "evil.example"}).status_code == 403
    assert c.post("/api/settings", json=dict(source="yahoo", api_key="key", api_secret="sec"), headers=hd).status_code == 200
    assert "sec" not in c.get("/api/status").get_json().values()
    if os.name == "posix":  # Windows has no mode bits; there the user's profile folder is private by its ACL
        assert (tmp_path / "config.json").stat().st_mode & 0o77 == 0
    assert c.get("/callback?status=success&request_token=RT&state=wrong").status_code == 400
    c.get("/login")
    from urllib.parse import parse_qs, urlparse
    state = parse_qs(parse_qs(urlparse(c.get("/login").location).query)["redirect_params"][0])["state"][0]
    assert c.get(f"/callback?status=success&request_token=RT&state={state}").status_code == 302
    h = c.get("/api/holdings").get_json()[0]
    assert h["qty"] == 10 and h["pnl"] == 100 and h["action"] is None


def test_demo_scan_end_to_end(web):
    app, c, hd = web
    app.engine.scan("demo")
    app.engine.backtest("demo")
    r = c.get("/api/results").get_json()
    assert len(r["scan"]["rows"]) == 60 and r["backtest"]["trades"] > 30
    for x in r["scan"]["rows"]:
        if "BUY" in x["action"]:
            assert x["plan"]["rr"] >= pl.MIN_RR and x["tech"] >= pl.BUY_SCORE
    s = c.get("/api/stock/DEMO001").get_json()
    assert len(s["votes"]) >= 30 and len(s["candles"]) == 1000


def test_every_buy_has_research_and_risks(web):
    app, c, _ = web
    app.engine.scan("demo")
    buys = [r["symbol"] for r in app.engine.store.blob("scan")["rows"] if "BUY" in r["action"]]
    assert buys
    for s in buys:
        j = c.get("/api/stock/" + s).get_json()
        assert j["profile"]["about"] and len(j["risks"]) >= 1 and j["history"]


def test_expired_login_is_explained(web):
    app, c, _ = web
    app.engine.kite.access_token = "old"
    app.engine.kite.holdings = lambda: (_ for _ in ()).throw(KiteError("bad", "TokenException"))
    assert "expired" in c.get("/api/holdings").get_json()["error"]
    assert not c.get("/api/status").get_json()["logged_in"]

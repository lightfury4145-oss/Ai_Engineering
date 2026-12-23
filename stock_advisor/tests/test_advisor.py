import inspect
import sys
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
import advisor.kite as kite_mod
from advisor import backtest as bt, methods as m, plan as pl
from advisor.data import IST, KiteSource, clean, equities, last_session, synthetic
from advisor.engine import advise
from advisor.fundamentals import score_fundamentals
from advisor.kite import KiteError, ReadOnlyKite
from advisor.store import Store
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
    r = bt.run(Fake(), "x", [str(i) for i in range(1, 61)], lambda *a: None)
    lo, hi = r["excess_ci"]
    assert lo - .15 < -100 * pl.COST < hi + .15
    assert "Beat" not in r["verdict"]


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
    assert advise(80, good, None, True, True)[0] == "BUY"
    assert advise(30, good, 90, True, True)[0] == "AVOID"


def test_fundamentals():
    good = dict(sector="Technology", returnOnEquity=.3, profitMargins=.2, revenueGrowth=.2, debtToEquity=10, trailingPE=14, priceToBook=2)
    bad = dict(sector="Technology", returnOnEquity=.01, profitMargins=-.1, revenueGrowth=-.2, debtToEquity=300, trailingEps=-4)
    assert score_fundamentals(good)["score"] > 90 and score_fundamentals(bad)["score"] < 10
    assert score_fundamentals({"trailingPE": 10}) is None
    bank = score_fundamentals(dict(good, sector="Financial Services", debtToEquity=900))
    assert "Debt / equity" not in [i["name"] for i in bank["items"]]
    assert score_fundamentals(dict(good, trailingPE="Infinity", priceToBook=float("nan")))["score"] > 80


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
    for p in ("/orders", "/orders/regular", "/gtt/triggers", "/portfolio/holdings/authorise", "/instruments/NSE/../../orders", "/user/profile\n"):
        with pytest.raises(PermissionError):
            k._get(p)
    src = inspect.getsource(kite_mod)
    assert src.count("http.post") == 1 and "http.put" not in src and "http.delete" not in src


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
    assert len(s["votes"]) >= 30 and len(s["candles"]) == 180


def test_expired_login_is_explained(web):
    app, c, _ = web
    app.engine.kite.access_token = "old"
    app.engine.kite.holdings = lambda: (_ for _ in ()).throw(KiteError("bad", "TokenException"))
    assert "expired" in c.get("/api/holdings").get_json()["error"]
    assert not c.get("/api/status").get_json()["logged_in"]

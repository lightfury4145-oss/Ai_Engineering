"""A statistical prediction model, judged only on dates it never saw.

Question it answers: over the next 20 sessions, will this stock beat the median
stock? A coin flip scores 50%, so any skill is easy to see.

Walk-forward: train on the past, predict the next six months, roll on. Training
rows whose 20-day outcome overlaps the test period are dropped. Settings were
fixed before looking at results and are not tuned to improve them.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

HORIZON, STEP, FOLD, FIRST_TRAIN = 20, 5, 125, 400
MIN_ROWS = 3000


def features(d, votes, info, score):
    c = d.close
    f = votes.copy()
    f.columns = [m for _, m in votes.columns]
    return f.assign(score=score, ret5=c.pct_change(5, fill_method=None), ret20=c.pct_change(20, fill_method=None),
                    atr_pct=info["atr"] / c, rvol=info["rvol"], from_high=c / info["hi52"] - 1,
                    from_low=c / info["lo52"] - 1, log_turnover=np.log1p(info["turnover"])).astype("float32")


def sample(d, votes, info, score, calendar, ok):
    """Rows on every 5th market date (same dates for all stocks), plus the 20-day outcome."""
    f = features(d, votes, info, score)
    # Buy at the next close, so the prediction is never credited with a price it used.
    f["fwd"] = d.close.shift(-HORIZON - 1) / d.close.shift(-1) - 1
    f["t"] = calendar.get_indexer(d.index)
    keep = (f.t >= 0) & (f.t % STEP == 0) & score.notna() & ok
    return f[keep]


def _new():
    from sklearn.ensemble import HistGradientBoostingClassifier
    return HistGradientBoostingClassifier(max_iter=120, learning_rate=0.05, max_leaf_nodes=15,
                                          min_samples_leaf=200, l2_regularization=1.0, random_state=0)


def block_ci(per_date, block=6, draws=2000):
    """95% range for a mean of per-date values, resampling blocks because outcomes overlap."""
    x = np.asarray(per_date, float)
    x = x[np.isfinite(x)]
    if len(x) < 4 * block:
        return None
    g = np.random.default_rng(0)
    starts = g.integers(0, len(x) - block + 1, (draws, int(np.ceil(len(x) / block))))
    means = x[(starts[..., None] + np.arange(block)).reshape(draws, -1)].mean(1)
    return [float(q) for q in np.percentile(means, [2.5, 97.5])]


def rank_ic(t, col):
    return t.groupby("t")[[col, "fwd"]].apply(lambda g: g[col].corr(g.fwd, method="spearman"))


def evaluate(rows, calendar, progress=lambda *a: None):
    """Returns (report, fitted model on all known outcomes or None, feature names)."""
    known = rows[rows.fwd.notna()].copy()
    names = [c for c in rows.columns if c not in ("fwd", "t", "symbol")]
    if len(known) < MIN_ROWS:
        return dict(verdict="Too little data to train a prediction model.", folds=[]), None, names
    med = known.groupby("t").fwd.transform("median")
    known["y"] = (known.fwd > med).astype(int)
    first, last = int(known.t.min()), int(known.t.max())
    out, folds = [], []
    starts = list(range(first + FIRST_TRAIN, last + 1, FOLD))
    for n, a in enumerate(starts):
        progress(n, len(starts), "")
        tr = known[known.t + HORIZON + 1 < a]
        te = known[(known.t >= a) & (known.t < a + FOLD)]
        if len(tr) < MIN_ROWS or len(te) < 200:
            continue
        p = _new().fit(tr[names], tr.y).predict_proba(te[names])[:, 1]
        te = te.assign(p=p)
        out.append(te)
        folds.append(dict(period=f"{calendar[a]:%b %Y} to {calendar[int(te.t.max())]:%b %Y}", trained_on=len(tr),
                          tested_on=len(te), accuracy=round(100 * float(((p > .5) == te.y).mean()), 1)))
    if not out:
        return dict(verdict="Too little history to test a prediction model fairly.", folds=[]), None, names
    t = pd.concat(out)
    from sklearn.metrics import roc_auc_score
    ic, rule_ic = rank_ic(t, "p"), rank_ic(t, "score")
    ci = block_ci(ic)
    t["decile"] = t.groupby("t").p.transform(lambda x: np.ceil(10 * x.rank(pct=True)))
    t["excess"] = t.fwd - t.groupby("t").fwd.transform("mean")
    dec = t.groupby("decile").agg(p=("p", "mean"), hit=("y", "mean"), excess=("excess", "mean"), n=("y", "size"))
    acc_by_date = ((t.p > .5) == t.y).groupby(t.t).mean()
    acc_ci = block_ci(acc_by_date)
    top = t[t.decile == 10].groupby("t").excess.mean()
    if ci is None:
        verdict = "Too few test dates to judge the prediction model."
    elif ci[0] > 0 and (block_ci(top) or [0])[0] <= 0:
        verdict = ("The prediction model ranked stocks better than chance on dates it had not seen, but its top picks did "
                   "not clearly beat the average stock. Use it to avoid weak stocks, not as a reason to buy.")
    elif ci[0] > 0:
        verdict = "The prediction model ranked stocks better than chance on dates it had not seen. The edge is small, and past skill can fade."
    else:
        verdict = "The prediction model has NOT shown skill on dates it had not seen. Ignore its forecasts."
    pct = lambda x: None if x is None else [round(100 * v, 2) for v in x]
    report = dict(
        verdict=verdict, skilled=bool(ci and ci[0] > 0), trained_on=len(known), tested_on=len(t),
        stocks=int(rows.symbol.nunique()), first=f"{calendar[first]:%b %Y}", last=f"{calendar[last]:%b %Y}",
        accuracy=round(100 * float(((t.p > .5) == t.y).mean()), 1), accuracy_ci=pct(acc_ci),
        auc=round(float(roc_auc_score(t.y, t.p)), 3), brier=round(float(((t.p - t.y) ** 2).mean()), 4),
        ic=round(float(ic.mean()), 3), ic_ci=None if ci is None else [round(v, 3) for v in ci],
        rule_ic=round(float(rule_ic.mean()), 3), rule_ic_ci=(lambda c: c and [round(v, 3) for v in c])(block_ci(rule_ic)),
        top_decile=round(100 * float(top.mean()), 2), top_decile_ci=pct(block_ci(top)),
        deciles=[dict(decile=int(k), forecast=round(100 * r.p, 1), actual=round(100 * r.hit, 1),
                      excess=round(100 * r.excess, 2), n=int(r.n)) for k, r in dec.iterrows()], folds=folds)
    return report, _new().fit(known[names], known.y), names

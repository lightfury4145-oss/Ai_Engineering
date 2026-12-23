"""Company background and risk flags for one share. Facts only: nothing is guessed."""
from __future__ import annotations

import logging
import time

from .fundamentals import number, pe_conflict

log = logging.getLogger(__name__)
MAX_AGE = 7 * 86400
ABOUT = ("longName sector industry longBusinessSummary fullTimeEmployees website city marketCap beta "
         "dividendRate heldPercentInsiders heldPercentInstitutions").split()
LINES = {"Sales": ("income_stmt", "Total Revenue"), "Operating profit": ("income_stmt", "Operating Income"),
         "Net profit": ("income_stmt", "Net Income"), "Total debt": ("balance_sheet", "Total Debt"),
         "Shareholders' equity": ("balance_sheet", "Stockholders Equity"),
         "Operating cash flow": ("cashflow", "Operating Cash Flow"), "Free cash flow": ("cashflow", "Free Cash Flow")}
CRORE = 1e7


def fetch(symbol, store, demo=False):
    """Company profile, cached for a week. Returns {} when the source has nothing."""
    if demo:
        return dict(about=dict(longName="Made-up company", longBusinessSummary="An invented company for demo mode."),
                    years=[], news=[], at=time.time())
    old = store.blob(f"research:{symbol}")
    if old and time.time() - old["at"] < MAX_AGE:
        return old
    import yfinance as yf
    t = yf.Ticker(f"{symbol}.NS")
    info = {}
    for wait in (0, 2, 5):  # Yahoo refuses some requests when many are made in a row
        time.sleep(wait)
        try:
            info = t.info or {}
        except Exception as e:  # yfinance raises many unrelated types
            log.warning("research %s: %s", symbol, type(e).__name__)
        if any(info.get(k) is not None for k in ABOUT):
            break
        t = yf.Ticker(f"{symbol}.NS")
    else:
        return old or {}  # not saved, so opening the stock later tries again
    out = dict(about={k: info[k] for k in ABOUT if info.get(k) is not None}, years=[], news=[], at=time.time())
    years, complete = {}, bool(out["about"])
    for label, (sheet, row) in LINES.items():
        try:
            df = getattr(t, sheet)
        except Exception as e:
            log.warning("%s %s: %s", symbol, sheet, type(e).__name__)
            complete = False
            continue
        if df is not None and row in df.index:
            for when, v in df.loc[row].items():
                v = number(float(v))
                if v is not None:
                    years.setdefault(f"{when:%b %Y}", {"_": str(when)})[label] = round(v / CRORE, 1)
    out["years"] = [dict(year=k, **{a: b for a, b in v.items() if a != "_"})
                    for k, v in sorted(years.items(), key=lambda kv: kv[1]["_"])]
    # Statements in a foreign currency must not be shown as rupees.
    out["currency"] = info.get("financialCurrency") or "INR"
    try:
        for n in (t.news or [])[:6]:
            c = n.get("content") or {}
            url = ((c.get("canonicalUrl") or {}).get("url") or "")
            if c.get("title") and url.startswith("https://"):
                out["news"].append(dict(title=c["title"], url=url, date=(c.get("pubDate") or "")[:10],
                                        source=(c.get("provider") or {}).get("displayName", "")))
    except Exception as e:
        log.info("news %s: %s", symbol, type(e).__name__)
    if complete:
        store.set_blob(f"research:{symbol}", out)
    return out


def price_history(close):
    last, out = float(close.iloc[-1]), []
    for label, n in (("1 month", 21), ("6 months", 125), ("1 year", 250), ("3 years", 750)):
        if len(close) > n:
            out.append(dict(period=label, ret=round(100 * (last / float(close.iloc[-1 - n]) - 1), 1)))
    dd = close / close.cummax() - 1
    out.append(dict(period="Worst fall in the last 5 years", ret=round(100 * float(dd.min()), 1)))
    return out


def risks(raw, profile, row, d, info):
    """Plain-language warnings, each tied to a figure."""
    out, f = [], {k: number(v) for k, v in raw.items()}
    add = lambda text: out.append(text)
    bank = "financ" in str(raw.get("sector", "")).lower()
    de, eps, pe = f.get("debtToEquity"), f.get("trailingEps"), f.get("trailingPE")
    if eps is not None and eps <= 0: add(f"Loss-making: earnings per share are ₹{eps:.2f}.")
    if not bank and de is not None and de > 100: add(f"High debt: borrowings are {de / 100:.1f} times shareholders' money.")
    if not bank and (f.get("currentRatio") or 9) < 1: add(f"Short-term bills exceed short-term assets (current ratio {f['currentRatio']:.2f}).")
    if not bank and (f.get("freeCashflow") or 0) < 0: add("Free cash flow is negative: the business spends more cash than it brings in.")
    if conflict := pe_conflict(raw):
        pe = max(conflict)
        add(f"Yahoo's figures disagree: the P/E works out as {conflict[0]:.0f} or {conflict[1]:.0f}. The higher one is used here; check the latest results.")
    if pe and pe > 60: add(f"Expensive: the price is {pe:.0f} times yearly earnings, so disappointment could hurt.")
    if (f.get("revenueGrowth") or 0) < 0: add(f"Sales are shrinking ({f['revenueGrowth']:.1%} against a year ago).")
    if (f.get("earningsGrowth") or 0) < 0: add(f"Profits are shrinking ({f['earningsGrowth']:.1%} against a year ago).")
    ys = [y["Net profit"] for y in profile.get("years", []) if "Net profit" in y]
    if len(ys) >= 3 and min(ys) < 0: add(f"Made a yearly loss at least once in the last {len(ys)} reported years.")
    ins = f.get("heldPercentInsiders")
    if ins is not None and ins < .2 and not bank: add(f"Promoters and insiders hold only {ins:.0%}.")
    if (f.get("marketCap") or 1e18) < 5e10: add(f"Small company (₹{f['marketCap'] / CRORE:,.0f} crore): prices can move sharply.")
    a = float(info["atr"].iloc[-1] / d.close.iloc[-1])
    if a > .035: add(f"Volatile: it typically moves {a:.1%} a day.")
    if not row["liquid"]: add("Thinly traded or very low-priced: selling quickly may be hard.")
    fall = float(d.close.iloc[-1] / d.high.tail(250).max() - 1)
    if fall < -.3: add(f"Trades {-fall:.0%} below its one-year high.")
    if len(d) < 750: add("Less than three years of price history, so patterns are less reliable.")
    if not raw: add("No company financials were available. Check the annual report before buying.")
    add("General risks: market falls, news, regulation and company-specific events that no chart can foresee.")
    return out


def peers(row, rows):
    """Where the company stands among scanned companies in the same industry."""
    same = [r for r in rows if row.get("industry") and r.get("industry") == row["industry"] and r.get("mcap")]
    same.sort(key=lambda r: -r["mcap"])
    return [dict(symbol=r["symbol"], name=r["name"], mcap=round(r["mcap"] / CRORE), fund=r["fund"], tech=r["tech"],
                 me=r["symbol"] == row["symbol"], rank=i + 1) for i, r in enumerate(same)
            if i < 6 or r["symbol"] == row["symbol"]]



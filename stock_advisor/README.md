# Stock advisor

Runs on your own computer. It reads your Kite holdings, analyses NSE shares, and suggests what to
buy, at what price, where to sell for profit, and where to get out if it goes wrong.
It contains no code that can place, change or cancel an order.

## Start it

Needs Python 3.11 or newer.

```bash
cd stock_advisor
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

Your browser opens http://127.0.0.1:5000. Press **Scan the market**. To look around first with
made-up companies, choose **Demo** in Settings.

## Connect Kite

1. Create an app at https://developers.kite.trade with the redirect URL `http://127.0.0.1:5000/callback`.
2. Paste its API key and secret into **Settings**, save, then press **Log in to Kite**.
   You sign in on Zerodha's own page; this app never sees your password.
3. Kite ends every login early each morning, so log in again each day.

| Price source | Cost | Notes |
|---|---|---|
| Yahoo Finance | Free | Works with Kite's free Personal plan, which covers holdings but not price history |
| Kite Connect | Rs 500 a month (check Zerodha for the current price) | Official data, about 3 stocks a second on the first scan |

Fundamentals always come from Yahoo Finance, because Kite does not offer them.

## How it decides

1. **Charts.** Every share gets more than 30 methods in five groups: trend (moving averages, Supertrend, ADX,
   Ichimoku, Parabolic SAR, Aroon, Minervini template), momentum (RSI, MACD, stochastic, CCI, divergence,
   strength against Nifty), volume (OBV, money flow, VWAP), price structure (breakouts, swing highs and lows,
   candlesticks, double tops and bottoms, head and shoulders, triangles, pivots) and volatility (Bollinger, Keltner,
   squeeze). They blend into a score from 0 to 100. The weights are judgement, not fitted to past data.
2. **Prices.** Entry, target and stop come from support and resistance, volume profile, Fibonacci levels and
   the stock's normal daily range (ATR).
3. **Fundamentals.** The 200 best charts and your holdings are checked on quality, growth, safety and value.
4. **BUY** needs a chart score of 65 (70 when Nifty is below its 200-day average), a reward of at least 1.5 times
   the risk, enough daily trading to get out, and no weak fundamentals.

Not included: Elliott waves and Gann (too subjective to test), news, options data, and intraday trading.

## Before you use real money

- Run the **Backtest** after your first scan. It replays the chart rules over the downloaded history, after costs, and says
  plainly whether they beat holding the average stock. If they did not, do not follow the signals.
- Watch **Track record** for a few months. Every suggestion is saved and followed to its end.
- Suggestions can lose money, and this is not registered investment advice. It is for your own use; giving
  its suggestions to other people in India may need SEBI registration.

## Files

`advisor/methods.py` methods · `plan.py` prices and trade simulation · `engine.py` scan and advice ·
`backtest.py` · `fundamentals.py` · `kite.py` read-only client · `data.py` price sources.
`data/` holds your key, login and cache; it is ignored by git and must stay private.
Run the tests with `pip install pytest && pytest`.

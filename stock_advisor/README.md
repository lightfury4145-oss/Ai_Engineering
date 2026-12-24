# Stock advisor

Runs on your own computer. It reads your Kite holdings, analyses NSE shares, and suggests what to
buy, at what price, where to sell for profit, and where to get out if it goes wrong.
It contains no code that can place, change or cancel an order.

## Install it

**Windows and Mac.** On GitHub open **Actions**, then **Stock advisor**, then the latest green run. Under *Artifacts*
download `StockAdvisor-Windows` or `StockAdvisor-macOS` (you must be signed in to GitHub), unzip it, and run
`StockAdvisor-Setup.exe` or open `StockAdvisor.dmg`. The app is not signed with a paid certificate, so Windows shows
"Windows protected your PC" (More info, Run anyway) and Mac needs a right-click, then Open.
The Mac build is for Apple silicon.

**Windows, from the source files.** Double-click `START.bat`. The first start installs what is needed, including Python if missing.

**From source, any system.** Needs Python 3.11 or newer.

```bash
cd stock_advisor
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python main.py                   # add --browser to use your browser instead of a window
```

Press **Scan the market**. To look around first with made-up companies, choose **Demo** in Settings.
The first real scan downloads five years of prices for about 2,400 shares, so allow 10 minutes or more.

## Add the local AI (optional)

1. Install Ollama from https://ollama.com and start it.
2. In **Settings**, press **Download gemma3:4b** (a few GB, once). You can choose any other local model you have.

The AI writes research notes and answers questions using only the facts the app shows. It has no tools, cannot see your
account, and does not decide the advice. Cloud-hosted Ollama models are hidden, so nothing you ask leaves
your computer. Without a graphics card, a note takes a few minutes.

## Connect Kite

1. Create an app at https://developers.kite.trade with the redirect URL `http://127.0.0.1:8765/callback`.
2. Paste its API key and secret into **Settings**, save, then press **Log in to Kite**.
   You sign in on Zerodha's own page; this app never sees your password.
3. Kite ends every login early each morning, so log in again each day.

| Price source | Cost | Notes |
|---|---|---|
| Yahoo Finance | Free | Works with Kite's free Personal plan, which covers holdings but not price history |
| Kite Connect | Rs 500 a month (check Zerodha for the current price) | Official data, about 3 stocks a second on the first scan |

Fundamentals always come from Yahoo Finance, because Kite does not offer them.

The advice is worked out from daily closing prices. **Price now** on the buy list is fetched separately: every 5 minutes from
Yahoo (which can lag the market by several minutes), or every minute from Kite's paid plan.

## How it decides

1. **Charts.** Every share gets more than 30 methods in five groups: trend (moving averages, Supertrend, ADX,
   Ichimoku, Parabolic SAR, Aroon, Minervini template), momentum (RSI, MACD, stochastic, CCI, divergence,
   strength against Nifty), volume (OBV, money flow, VWAP), price structure (breakouts, swing highs and lows,
   candlesticks, double tops and bottoms, head and shoulders, triangles, pivots) and volatility (Bollinger, Keltner,
   squeeze). They blend into a score from 0 to 100. The weights are judgement, not fitted to past data.
2. **Prices.** Entry, target and stop come from support and resistance, volume profile, Fibonacci levels and
   the stock's normal daily range (ATR).
3. **Fundamentals.** Every possible buy, the 200 best charts and your holdings are checked on quality, growth, safety and value.
   If the figures cannot be fetched, the stock is marked WATCH, never BUY.
4. **BUY** needs a chart score of 65 (70 when Nifty is below its 200-day average), a reward of at least 1.5 times
   the risk, enough daily trading to get out, and no weak fundamentals.

Not included: Elliott waves and Gann (too subjective to test), news, options data, and intraday trading.

## You stay in control of the money

- The app can only *read* from Kite: profile, holdings, prices. Every request is checked against a short read-only list,
  and a test fails the build if order code ever appears.
- **Review on Kite** opens Zerodha's own page with the order filled in. Nothing happens unless you confirm it there.
- Alerts only notify you, and only while the app is open.

## How well does it work? Read this before using real money

Tested on 23 December 2026 with Yahoo Finance prices for about 2,000 NSE shares, November 2022 to December 2026.

| Buy and sell rules | Result |
|---|---|
| Simulated trades | 24,162 |
| Trades that made money | 31.8% |
| Average result per trade, after 0.4% costs | +0.05% |
| Compared with holding the average stock on the same days | **-0.54 points per trade** (95% range -0.69 to -0.39) |
| One account, 10 stocks at a time | +0.6% in total, worst fall -44.6% |
| Average stock, held | +81.1% in total, worst fall -27.6% |
| Nifty 50, held | +38.9% in total, worst fall -15.8% |

**The buy signals lost to simply holding.** Treat the list as a starting point for research, not as trades to copy.

| Prediction model (dates it had not seen) | Result |
|---|---|
| Accuracy at picking which stocks beat the median over 20 days | 52.5% (a coin flip gets 50%; 95% range 51.4% to 53.5%) |
| Weakest tenth compared with the average stock | -1.08% over 20 days |
| Best tenth compared with the average stock | +0.38% (95% range -0.25% to +0.94%, so not proven) |

It has slight skill, mostly at spotting stocks to avoid. It was trained on 214,461 samples from that download, not on all market
history. Prices from before an unadjusted split, demerger or long trading gap are ignored.
Delisted companies are missing, which flatters every figure, and fundamentals could not be tested because
free sources only give today's numbers. **Performance** in the app repeats all of this on your own data.

This is not registered investment advice. Giving its suggestions to other people in India may need SEBI registration.

## Files

`advisor/methods.py` chart methods · `plan.py` price levels and trade simulation · `engine.py` scan and advice ·
`backtest.py` and `model.py` testing · `fundamentals.py` and `research.py` companies · `ai.py` local AI · `watch.py` alerts ·
`kite.py` read-only client · `data.py` price sources · `packaging/` installers.

Everything is stored on your computer: in `data/` when run from source, otherwise in
`%LOCALAPPDATA%\StockAdvisor` (Windows) or `~/Library/Application Support/StockAdvisor` (Mac).
It includes your Kite key and daily login, unencrypted but in your own user folder, so do not share it.

Tests: `pip install pytest && pytest`. Installers: `pip install pyinstaller && pyinstaller packaging/stock_advisor.spec`.

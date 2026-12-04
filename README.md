# Market data

Daily closing prices for the Market data tab of Portfolio Builder, in euro. Market prices only: no client data.

- `market-data.json`: about three years of daily closes for 14 markets (shares, bonds, the US 10-year yield, global property, gold, Brent oil and the VIX). Prices are converted to euro at the same day's exchange rate; the yield and the VIX are kept as they are.
- `market_fetch.py`: downloads the closes from Yahoo Finance and builds the file.
- `.github/workflows/update.yml`: runs the script every weekday evening after the US close and saves the new file here. It can also be run by hand from the **Actions** tab (Update market data → Run workflow).

Portfolio Builder reads `market-data.json` from this repository by itself; nothing needs downloading or uploading.

Source: Yahoo Finance, for the adviser's own information. Past performance is not a reliable guide to future performance.

## Regime watch (ORBIS)

- `regime.json`: today's early-warning signals for each change of phase in the economic cycle (shares, credit spreads, yield curve, volatility, commodities, inflation expectations, jobless claims, unemployment, inflation, policy rates, US activity, euro-area sentiment and inflation), and the status of each possible next phase: watch, first switch or full switch.
- `regime-config.json`: the phase we are in now, set by the adviser, plus BlackRock's latest view as context (never counted in the signals).
- `regime-history.json`: the daily record the script uses to check how long a signal has held.
- `regime_fetch.py` and `.github/workflows/regime.yml`: run every weekday evening after the market data. New alerts, sharp one-week moves and a monthly check of the economic data are posted as an issue here, which GitHub e-mails to the owner.

Sources: Yahoo Finance, FRED (Federal Reserve Bank of St. Louis), Eurostat. Public data only; nothing client-related.

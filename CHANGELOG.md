# Changelog

## 1.0.2

- Helius wallet-history backfill (`python -m rugstat backfill-wallets`) for tracked traders: SWAP history, pump.fun and PumpSwap, resume cursor, 5 requests/second by default, backoff on 429.
- Clean trade rows (deduped, failed and zero-amount rows dropped, ambiguous swaps flagged) plus a raw JSON archive under `data/helius_raw/` and a validation report.
- FIFO rounds with partial exits feed Timing Lab and Tracked Traders. Coin pages show those trades and the coin age at the trade.
- Live wallet tracker (`python -m rugstat wallet-tracker`) uses the free PumpPortal account-trade stream, with Helius gap-fill after a disconnect.
- Wallets page: Data Quality panel and a Backfill button. `HELIUS_API_KEY` may be a bare key or a URL containing `api-key=`.
- Paper account starts at `paper.starting_balance_usd` (1000), sizes trades from current equity using the logged SOL price, and refuses entries when cash is short or the daily loss limit is hit. Balance, equity, and ROI show on Paper P&L and the status bar. The balance survives restarts and returns to the starting amount only from Reset paper account, which archives the old run.
- Shutdown flushes and fsyncs every CSV writer, repairs a torn last CSV line on startup, writes state files by temp-then-replace, and zips `data/` into `data/backups/` (last 7) on shutdown and from `maintenance`.

## 1.0.1

- New dashboard: near-black layout, lime accents, RUGSTAT wordmark, sidebar, and status bar.
- Live Feed and Coin Screen (score, gates, bonding curve, tracked-trader badges, snapshot candles).
- Tracked Traders list and profile, with pins stored in the control table.
- Timing Lab: separate panels, log-scale exit multiples from 1x past 100x, profitable traders with more than 30 trades a month, adjustable thresholds, bootstrap intervals, sample size, and a not-enough-data state under 30 observations.
- Wallet CSV import (base58, 32–44 characters, deduped) appended to `config/tracked_wallets.csv`, then profiles refreshed from stored trades.
- Dashboard port default remains 8790 (`RUGSTAT_DASHBOARD_PORT` overrides config).

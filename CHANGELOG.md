# Changelog

## 1.0.6

- Hard entry filters: market cap below $10,000 is rejected with no score override. Entries also need a positive 5-minute change, buy ratio at least 0.55, and rising volume. Long entries are capped at 4 per rolling hour.
- Expected move must be at least 2× round-trip costs. Sizes where fees are a large share of the position are skipped. Closed trades keep the net-of-fee split.
- Normal max hold is 24 hours. A coin that keeps trending, with buy ratio and score still high, can be held up to 4 days while the trailing stop stays on. The old 20-minute timer is no longer what closes new paper trades.
- Every entry, exit, and rejection stores a plain-English why. Rejections show on /feed under the Rejected filter and stay out of the default list.
- Live trading stays locked unless paper also has at least 50 closed longs, win rate at least 55%, and positive net P&L after fees, on top of the existing gates and the dashboard confirmation. Progress is on the Live page.
- New `why` column and `entry_rejections` table are additive. Existing rows and wallets are kept. Postgres adds the column with `ADD COLUMN IF NOT EXISTS`.

## 1.0.5

- Paper entries record a fee split (gross, swap fee, priority fee, slippage estimate, net, hold, exit reason) and skip when the expected move cannot clear round-trip costs.
- `python -m rugstat analyze-holds` writes a proposed exit config and does not apply it. Approve it on the Paper page.
- Exits can sell part at the take-profit and trail the rest, fail fast when buy pressure dies, and skip the timer while price is still trending. A confluence buy's traders selling is an exit.
- `python -m rugstat gate-audit` counts later +100% and rugged outcomes for each rejecting gate. It does not change gates.
- Shadow mode still does not trade the model. Assist and primary blend the model probability into size inside the existing caps.
- `/feed` lists local alerts and, when present, `feed/alerts.jsonl` from the private `feed` branch. Schema is in `docs/feed.md`.

## 1.0.4

- Wallet matching: position builder, confluence (2+ quality clusters within 10 minutes on a $10K+ coin), trader-factor cap stays ×1.25, 90-day history settings, optional `data/seed/pumpfun_leaderboard.csv`.
- `python -m rugstat verify-helius` checks Parsed Events and records a fallback to Enhanced Transactions when that API is not on the free tier. The wallet tracker stays on signature polling until that check says Parsed Streams work. PumpPortal paid streams stay off.
- Scores renormalize over components that have data. Whale, narrative, and callout are left out when this coin has no such data, instead of counting as zero. `components_available` is stored on the score.
- Paper buys use `paper.buy_threshold` (default 60). The live threshold stays 70.
- `run-all` and each service take an OS lock under `data/locks/` and exit 49 if another instance holds it.
- Research shorts stay out of the $1,000 account and the long-trade P&L.
- LightGBM shadow model (`ml.mode: shadow`). `ml-train`, `ml-status`, and a nightly `ml` service. Assist can scale size. Primary can replace the score threshold and still cannot skip the safety gates.

## 1.0.3.1

- Wallets page no longer errors when a tracked wallet has no profile stats. Missing win rate and 30-day PnL show “no data yet”.

## 1.0.3

- Paper daily loss limit is off unless `paper.daily_loss_limit_enabled` is true. Loss streaks are logged and do not stop paper. Pause still stops it. The live trader lock is unchanged.
- When cash cannot cover the next paper entry, the run is archived under `data/paper_runs/` and a new run starts at `paper.starting_balance_usd` ($1,000). Paper P&L lists past runs.
- Bundled wallet seed in `data/seed/` (337 addresses). Startup import is idempotent and does not overwrite wallets you already added. `python -m rugstat wallets-status` prints counts and whether the poller heartbeat is fresh.
- `run-all` starts `wallet-tracker` and `backfill-worker`. The tracker does not use PumpPortal `subscribeAccountTrade` (paid; `subscribe_account_trades` stays false). It rotates Helius `getSignaturesForAddress` plus one enhanced parse for new signatures, planned to stay inside about 1,000,000 credits/month. The estimate is on the Wallets data-quality panel.
- Paper entries require market cap ≥ `paper.min_entry_mcap_usd` ($10,000). Coins under that are still logged and scored, tagged `pre_10k`, and not paper-traded. Coins and tracked trades store `mcap_at_entry` and `crossed_10k_utc_ms`. Timing Lab defaults to 10K+ and compares sub-10K vs 10K+ (n shown; not enough data below 30). A small momentum and structure bonus applies while a coin is holding above $10K. Gate logic is unchanged.
- Default paper sizing is `conviction` (not a fixed 0.14 SOL). Score 70–77 is 3–5% of equity, 78–84 is 6–10%, 85+ is 10–15%, then trader quality, a $10K hold, and buy pressure can raise it and weak structure or thin liquidity can lower it. Caps: `paper.max_single_trade_pct` 15, `paper.max_total_exposure_pct` 50, `paper.max_liquidity_pct` 2 of pool liquidity. The factor breakdown is stored on the trade and shown on the row and the Risk card. Manual and auto remain selectable.
- Pump.fun callouts: official Developer API `GET /v1/home-feed/new` (scope `content.read`) is wired and off until `sources.pumpfun_api.enabled` and `PUMPFUN_API_KEY`. There is no keyless public feed and the site is not scraped. The scorer records caller count with weight 0.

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

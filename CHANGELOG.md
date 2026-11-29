# Changelog

## 1.0.1

- New dashboard: near-black layout, lime accents, RUGSTAT wordmark, sidebar, and status bar.
- Live Feed and Coin Screen (score, gates, bonding curve, tracked-trader badges, snapshot candles).
- Tracked Traders list and profile, with pins stored in the control table.
- Timing Lab: separate panels, log-scale exit multiples from 1x past 100x, profitable traders with more than 30 trades a month, adjustable thresholds, bootstrap intervals, sample size, and a not-enough-data state under 30 observations.
- Wallet CSV import (base58, 32–44 characters, deduped) appended to `config/tracked_wallets.csv`, then profiles refreshed from stored trades.
- Dashboard port default remains 8790 (`RUGSTAT_DASHBOARD_PORT` overrides config).

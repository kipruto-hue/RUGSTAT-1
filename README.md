# RUGSTAT – Solana Meme-Coin Research & Paper Trading Terminal

**Public showcase** of a multi-module quant research system built primarily with **Grok Build / Cursor**.

> Core proprietary scoring logic, private wallet pipelines, ML training data, and live execution code remain private for IP reasons. This repository is a transparent overview of the architecture and current capabilities.

---

## What is RUGSTAT?

RUGSTAT is a live paper-trading research terminal focused on Solana meme coins. It continuously:

- Ingests new token launches
- Scores them with multi-factor weights + ML models
- Tracks high-performing wallets and reverse-engineers their entry/exit timing
- Runs gated paper trading with strict safety checks
- Maintains research layers (Timing Lab, Stats, Weights versioning, etc.)

The long-term goal is to run the entire system as a persistent **Grok Bot** entity for continuous research, paper trading, and (only after hard gates pass) small live size, with optional automated X callouts.

---

## Current Modules (v1.0.6)

| Module              | Description                                      | Status      |
|---------------------|--------------------------------------------------|-------------|
| Live Feed           | New launches with score, gates, curve, tracked traders | Live       |
| Paper P&L           | Paper trading engine with open/closed positions  | Live       |
| Timing Lab          | Entry/exit timing analysis from real traders     | Live       |
| Tracked Traders     | Monitoring 300+ wallets with performance metrics | Live       |
| ML                  | Shadow-mode models + feature importance          | Active     |
| Weights             | Versioned scoring system (hurdles for trades)    | Active     |
| Stats               | Hold-time bands, cohort analysis                 | Live       |
| Live Trading        | Hard-gated (currently locked until criteria met) | Locked     |

---

## Key Design Principles

- **Safety first**: Live trading is locked behind multiple hard gates (paper trade count, win rate, net P&L after fees, explicit confirmation phrase, size limits).
- **Data-driven**: Continuously collects real trader behavior for better entry/exit models.
- **Grok-native vision**: Built with Grok tools and intended to run fully on Grok Bot + higher compute for ML and 24/7 operation.
- **Research over hype**: Current focus is robust paper trading + research infrastructure, not claims of guaranteed alpha.

---

## Screenshots

*(Add 4–6 of your best screenshots here after uploading them)*

---

## Built with

- Grok Build / Cursor (primary development)
- Local collector + research loops
- Custom ML shadow models and weight versioning system

---

## Note for reviewers (Grok for Builders)

This project is an active, non-trivial quantitative research system already using Grok tools. The public repo intentionally excludes proprietary logic. Happy to provide a private walkthrough, additional architecture details, or a live demo if useful.




# RUGSTAT v1.0.6

Pump.fun coin evaluation + **paper-first** trading system. It collects new launches from free sources, scores every coin
(hard gates + 7 weighted rules), paper-trades the good ones with realistic fees/slippage, manages exits, grades outcomes,
profiles whales, and (later) can re-fit its weights. A Rust live trader (P7) is included but **hard-locked** until paper
trading proves itself.

> Not financial advice. Most pump.fun coins go to zero. Paper trade first.

## What runs

| Service | What it does | Writes |
|---|---|---|
| `collector` | PumpPortal free `subscribeNewToken`/`subscribeMigration`, bonding-curve reads (RPC), DexScreener, GeckoTerminal trending, RugCheck reports, tracked-wallet polling, SOL price | coins, snapshots, rug_checks, whale_trades, coin_trades, coin_events, sol_price |
| `ingest` | manual callout CSV + narrative notes, optional pump.fun Developer API plug-in (off) | callouts, narrative_notes |
| `scorer` | gates + rules -> score 0-100, decision skip/watch/paper/paper_high, alerts (alert.v1) | scores, alerts |
| `paper` | simulated buys/sells: 1.25% curve fee, 0.5% PumpPortal fee, network+priority fee, curve slippage, 2 s latency, 5% failed fills; kill switch | paper_trades |
| `exits` | rug / stop-loss / take-profit / trailing / whale-exit / momentum-fade / time exits for paper (and live) positions | exit_signals |
| `grader` | 30m/1h/24h labels, hold-time stats, band stats, live gate status, weight re-fit proposals | score_labels, gate_status, stats |
| `profiler` | finds wallets that bought runners early, backfills, promotes/demotes tracked wallets | wallet_profiles, tracked_wallets |
| `dashboard` | http://127.0.0.1:8790 - evaluations, coin pages, paper P&L, wallets, stats, weights, settings, pause/resume, live page | control |
| `gatekeeper` | (live path, pairs with the Rust trader on Postgres) turns approved alerts/exit signals into `order_requests` **only if** the live lock is open | order_requests |
| `trader/` (Rust) | P7 live trader - hard-locked, see below | live_trades, order_results |

Storage: **CSV** on the laptop (default, zero setup) or **Postgres** on the Mac mini. Same schema; `import-csv` moves
laptop data into Postgres later. Every row has `ts_utc_ms` (UTC epoch ms) and `local_ts` (Africa/Nairobi).

## Windows quickstart (laptop, CSV mode)

Install **Python 3.11+** from python.org (tick "Add python.exe to PATH") and Git. Then in PowerShell:

```powershell
cd $HOME\Documents
# unzip rugstat-v1.0.zip here, then:
cd rugstat
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1          # if blocked: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
pip install -r requirements.txt
copy .env.example .env                # optional: put a free HELIUS_API_KEY in .env (recommended)
python -m pytest -q                   # tests (Postgres tests skip without a DB)
python -m rugstat backfill-wallets --days 30
python -m rugstat backfill-worker     # steady 30-day backfill, resumable, Helius free tier
python -m rugstat wallet-tracker      # free Helius signature poll + enhanced parse (not the paid account-trade stream)
python -m rugstat wallets-status      # tracked count, trades, whether the poller heartbeat is fresh
python -m rugstat verify-helius       # Parsed Events probe; falls back to Enhanced if the free tier lacks it
python -m rugstat ml-status           # current LightGBM model, metrics, top features
python -m rugstat ml-train            # train when at least 500 labeled scores exist
python -m rugstat analyze-holds       # propose exit settings; does not apply them
python -m rugstat gate-audit          # later outcomes of coins each gate rejected
python -m rugstat run-all             # collector, tracker, backfill, nightly ml, dashboard, and the rest
```

Open **http://127.0.0.1:8790** for the dashboard. The port is `dashboard.port` in `config/config.yaml` (default 8790). `RUGSTAT_DASHBOARD_PORT` overrides it. Shortcut script: `.\ops\windows\run.ps1 setup|run|test|status|dashboard`.

Other commands:

```powershell
python -m rugstat status              # row counts + service heartbeats
python -m rugstat collector           # run one service on its own (collector|ingest|scorer|paper|exits|grader|profiler|dashboard)
python -m rugstat run-all --only collector,scorer,paper,exits,dashboard
python -m rugstat maintenance         # gzip finished CSV days (run daily)
python -m rugstat reset-paper         # new paper run (old trades are kept)
```

Keep the laptop awake while collecting: `powercfg /change standby-timeout-ac 0`. Data lives in `data\` (git-ignored).

### Settings (dashboard -> Overview / Paper)
Paper sizing defaults to **conviction** (score bands 3–15% of equity, 15% single-trade cap, 50% total exposure, 2% of pool liquidity). Manual (0.14 SOL) and auto (5% of equity, max 0.5 SOL) stay selectable. Alert
threshold (70) / high conviction (85). The paper daily loss limit is off unless you turn it on; a loss streak is logged and does not stop paper. Pause and resume still work. Settings persist in the `control` table. Weights live in `config/weights/w-000N.yaml`; new ones proposed by
the grader need approval on `/weights` (unless `grader.weights_auto_apply: true`).

### Manual inputs
* `config/tracked_wallets.csv` - seed wallets (ic1cle filled; the others are placeholders - paste real addresses, set `active=true`).
* `config/manual_inputs/callouts.csv` - callouts you see on X/Telegram (`mint,source,caller,note,ts_local`).
* Pump.fun callouts: the official Developer API has `GET /v1/home-feed/new` (scope `content.read`, bearer key). There is no keyless public feed, and this project does not scrape pump.fun. The collector stays off until `sources.pumpfun_api.enabled` is true and `PUMPFUN_API_KEY` is set. The scorer counts callers in the last 30 minutes with weight 0.
* `config/manual_inputs/narrative_notes.csv` - narratives you think are hot; `config/keywords.yaml` - keyword list.

## Mac mini deploy (Postgres, always-on)

```bash
brew install python@3.12 postgresql@17 && brew services start postgresql@17
# optional: brew install timescaledb  (then follow its post-install; migrate uses it if present)
createuser rugstat && createdb -O rugstat rugstat
git clone https://github.com/kipruto-hue/rugstat.git && cd rugstat
python3.12 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
cp .env.example .env    # set STORAGE=postgres, DATABASE_URL=postgresql://rugstat@localhost:5432/rugstat, HELIUS_API_KEY
set -a; source .env; set +a
python -m rugstat db migrate            # schema, daily partitions, per-service roles
python -m rugstat import-csv --from /path/to/laptop/data/csv --dry-run   # then without --dry-run
bash ops/install_mac.sh                 # launchd: run-all (KeepAlive) + nightly maintenance/backup 03:30
sudo pmset -a sleep 0 disksleep 0 autorestart 1   # never sleep, restart after power loss
```

Backups: `ops/backup.sh` (pg_dump custom format, 14 days kept in `~/rugstat-backups`). Restore with
`pg_restore -d rugstat rugstat-YYYYMMDD.dump`. Dashboard from another device: set `dashboard.host: 0.0.0.0` only on a
trusted LAN (there is no login). Default port is 8790 (`RUGSTAT_DASHBOARD_PORT` overrides `dashboard.port`).

## Put it on GitHub (kipruto-hue)

Create an **empty private** repo named `rugstat` on github.com/kipruto-hue first, then:

```powershell
cd rugstat
git init -b main
git add .
git status            # check: no .env, no data\, no keypair files listed
git commit -m "RUGSTAT v1.0"
git remote add origin https://github.com/kipruto-hue/rugstat.git
git push -u origin main
```

`.gitignore` already excludes `.env`, `data/`, `*keypair*`, `*.key`, `id.json`, `wallet*.json`, `.venv/`, `trader/target/`.

## Live trading (P7) - hard-locked

The Rust trader in `trader/` only exists so it is ready **after** paper trading proves out. Nothing in this repo creates
or funds a wallet or contains a key. It refuses to do anything unless **all** of these hold (checked in the Rust code and
again by the Python gatekeeper):

1. `STORAGE=postgres` (live needs the Mac mini DB).
2. Latest `gate_status.all_passed = true`: >= 200 paper trades, net P&L > 0, worst losing streak < 8, >= 3 stable weeks.
3. `live_enabled = true` (dashboard `/live`, only possible once gates pass).
4. A dashboard confirmation typing `I ACCEPT LIVE TRADING RISK`, less than 24 h old.
5. `live_size_sol > 0` (default **0**) and <= `live_max_size_sol` and <= hard cap 0.25 SOL.
6. A keypair file at `RUGSTAT_KEYPAIR_PATH` that is **outside** the repo folder (paths inside the repo are refused).
7. `RUGSTAT_DRY_RUN=true` by default: orders are built via PumpPortal Local API (`/api/trade-local`), signed locally and
   only **simulated** (`simulateTransaction`). Set `false` to actually send.

When ready (later): create a fresh hot wallet yourself with the Solana CLI, keep only a small balance on it, store the JSON
outside the repo (e.g. `C:\Users\you\rugstat-secrets\hot.json`), then:

```bash
# Rust 1.85+ (rustup.rs)
cd trader && cargo test                     # mock-endpoint tests; set RUGSTAT_TEST_PG_URL to also test SQL
cargo build --release
python -m rugstat gatekeeper                # in another terminal
DATABASE_URL=... RUGSTAT_KEYPAIR_PATH=/abs/path/outside/repo.json ./target/release/rugstat-trader
```

## Data sources & limits (free)

PumpPortal free websocket streams (paid trade streams are off), Solana public RPC or Helius free tier, DexScreener
(`/tokens/v1`, ~300 rpm), GeckoTerminal (~30 rpm), RugCheck public reports, CoinGecko SOL price. Per-source token
buckets are in `config/budget.yaml`; usage is written to `budget_usage`. pump.fun web pages are **never** scraped.

## Known gaps / approximations (v1.0)

* **Liquidity gate**: `$10,000` (spec) is impossible before graduation (curve max ~85 SOL ~= $6.1K) - so pre-graduation
  coins always fail it. Decide: keep, or lower `liquidity_min_usd` in `config/gates.yaml`.
* Without paid PumpPortal trade streams, buy/sell flow comes from curve-reserve changes + DexScreener txns; `unique_buyers_10m`
  is a buy-count proxy; momentum holder growth uses buy/sell counts unless RugCheck holder history exists.
* Tracked wallets are polled (`getSignaturesForAddress`) rather than websocket `logsSubscribe`; public RPC rate-limits
  heavily - a free Helius key is strongly recommended.
* Sell-flood 2-minute window is approximated from DexScreener's 5-minute counts; bundle share = same-slot buys in the
  first 2 slots or RugCheck insider share.
* Live: the Rust trader records entry/exit tx signatures but not fill prices; exits use the first snapshot after entry, and
  live P&L is not yet computed from on-chain fills. Transaction signing supports legacy + v0 messages only (others refused).
* Paper fills are simulated; real slippage on hot coins can be worse.

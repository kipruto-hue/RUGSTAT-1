"""RUGSTAT command line.

  python -m rugstat run-all                 # all services incl. gatekeeper (it never orders while the live lock is closed)
  python -m rugstat <service>               # collector | ingest | scorer | paper | exits | grader | profiler | dashboard | gatekeeper
  python -m rugstat db migrate [--print]    # Postgres schema (STORAGE=postgres)
  python -m rugstat import-csv --from data/csv [--dry-run]
  python -m rugstat maintenance             # gzip finished CSV days / create Postgres partitions
  python -m rugstat status                  # row counts + service heartbeats
  python -m rugstat reset-paper             # new engine_run_id (old paper trades stay stored)
  python -m rugstat backfill-wallets [--days 30] [--wallet ADDR]
  python -m rugstat wallet-tracker          # PumpPortal account trades; Helius fills gaps
  python -m rugstat backfill-worker         # steady 30-day Helius backfill, resumable
  python -m rugstat wallets-status          # tracked count, backfill progress, tracker subscription

The P7 Rust trader is separate: see trader/ and README 'Live trading (P7)'.
"""
from __future__ import annotations

import argparse
import importlib
import json
import os
import sys

SERVICES = {
    "collector": "rugstat.collector.main",
    "ingest": "rugstat.ingest.service",
    "scorer": "rugstat.scorer.scorer",
    "paper": "rugstat.paper.engine",
    "exits": "rugstat.exits.manager",
    "grader": "rugstat.grader.grader",
    "profiler": "rugstat.profiler.profiler",
    "dashboard": "rugstat.dashboard.app",
    "gatekeeper": "rugstat.gatekeeper.gatekeeper",
    "wallet-tracker": "rugstat.tracker.live",
    "backfill-worker": "rugstat.backfill.worker",
    "ml": "rugstat.ml.service",
}


def main(argv=None) -> int:
    os.environ["RUGSTAT_FOREGROUND"] = "1"
    ap = argparse.ArgumentParser(prog="rugstat", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command")
    ap.add_argument("sub", nargs="?")
    ap.add_argument("--from", dest="src", default=None)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--print", dest="print_only", action="store_true")
    ap.add_argument("--only", default=None, help="run-all: comma list of services")
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--wallet", default=None)
    a = ap.parse_args(argv)

    if a.command in SERVICES:
        from rugstat.common.config import load_config
        from rugstat.common.lock import INSTANCE_LOCK_EXIT, InstanceLock

        lock = InstanceLock(a.command, load_config().data_dir)
        if not lock.acquire():
            print(lock.message(), file=sys.stderr)
            return INSTANCE_LOCK_EXIT
        try:
            importlib.import_module(SERVICES[a.command]).main()
        except KeyboardInterrupt:
            print(f"{a.command} stopped", file=sys.stderr)
        finally:
            lock.release()
        return 0
    if a.command == "run-all":
        from rugstat.ops.run_all import run_all

        return run_all(a.only.split(",") if a.only else None)
    if a.command == "db" and a.sub == "migrate":
        from rugstat.common.config import load_config
        from rugstat.db.migrate import migrate

        stmts = migrate(load_config().database_url, print_only=a.print_only)
        if a.print_only:
            print(";\n\n".join(stmts) + ";")
        else:
            print(f"migrated ({len(stmts)} statements)")
        return 0
    if a.command == "import-csv":
        from rugstat.common.config import load_config
        from rugstat.storage.base import open_storage
        from rugstat.tools.import_csv import import_csv, print_report

        cfg = load_config()
        st = open_storage("admin", backend="postgres")
        print_report(import_csv(a.src or str(cfg.data_dir / "csv"), st, dry_run=a.dry_run))
        return 0
    if a.command == "maintenance":
        from rugstat.common.config import load_config

        cfg = load_config()
        if cfg.storage == "csv":
            from rugstat.common.durable import backup_data
            from rugstat.storage.csv_backend import gzip_old_days

            print(f"gzipped {gzip_old_days(cfg.data_dir / 'csv')} files")
            archived = backup_data(cfg.data_dir)
            if archived:
                print(f"backup {archived}")
        else:
            import psycopg

            from rugstat.db.migrate import ensure_partitions

            with psycopg.connect(cfg.database_url, autocommit=True) as c:
                print(f"partitions ensured: {ensure_partitions(c)}")
        return 0
    if a.command == "status":
        from rugstat.common.config import load_config
        from rugstat.common.time import now_ms
        from rugstat.storage.base import open_storage
        from rugstat.storage.registry import T

        cfg = load_config()
        st = open_storage("reader")
        print(f"storage={cfg.storage} data_dir={cfg.data_dir}")
        for t in T:
            try:
                print(f"  {t:22} {st.count(t, now_ms() - 86_400_000):>9} rows (24h)")
            except Exception as e:
                print(f"  {t:22} error {e}")
        d = cfg.data_dir / "status"
        for f in sorted(d.glob("*.json")) if d.exists() else []:
            j = json.loads(f.read_text(encoding="utf-8"))
            print(f"  [{f.stem}] {int((now_ms() - j.get('ts', 0)) / 1000)} s ago")
        return 0
    if a.command == "analyze-holds":
        from rugstat.analysis.holds import analyze, write_proposal
        from rugstat.common.config import load_config
        from rugstat.exits.rules import load_active
        from rugstat.matching.positions import build_positions
        from rugstat.storage.base import open_storage

        cfg = load_config()
        st = open_storage("reader")
        positions = build_positions(st.latest_all("whale_trades"))
        report = analyze(positions, st.latest_all("paper_trades"), load_active(cfg))
        path = cfg.data_dir / "status" / "exit_proposal.json"
        write_proposal(path, report)
        trader = report["trader"]
        print(f"winners={trader['n']} median_hold_s={trader['median_hold_s']} median_multiple={trader['median_multiple']}")
        print(f"paper_n={report['paper']['n']} median_hold_s={report['paper']['median_hold_s']} reasons={report['paper']['exit_reasons']}")
        print(f"proposed take_profit_pct={report['proposed'].get('take_profit_pct')} window_s={report['proposed'].get('default_window_s')}")
        print("not applied. Approve it on the Paper page. exits_auto_apply is false.")
        return 0
    if a.command == "gate-audit":
        from rugstat.analysis.gates import audit
        from rugstat.common.config import load_config
        from rugstat.storage.base import open_storage

        cfg = load_config()
        st = open_storage("reader")
        scores = [s for s in st.latest_all("scores") if not s.get("gates_passed")]
        prices = {}
        rugged = set()
        for score in scores:
            mint = score.get("mint")
            t0 = int(score.get("ts_utc_ms") or 0)
            path = [float(s["price_sol"]) for s in st.recent("snapshots", t0, mint=mint) if s.get("price_sol")]
            prices[score.get("id")] = path
        for sig in st.latest_all("exit_signals"):
            if str(sig.get("reason") or "").startswith("rug"):
                rugged.add(sig.get("mint"))
        report = audit(scores, prices, rugged)
        print(f"rejected={report['rejected']} loosened={report['loosened']}")
        for gate, bucket in sorted(report["gates"].items()):
            print(f"{gate} n={bucket['n']} plus_100={bucket['plus_100']} rugged={bucket['rugged']} unknown={bucket['unknown']}")
        return 0
    if a.command == "verify-helius":
        from rugstat.common.config import load_config
        from rugstat.matching.parsed import interpret_probe, write_capabilities

        cfg = load_config()
        status, body = 0, ""
        key = cfg.helius_api_key
        if not key:
            status, body = 0, "no key"
            result = {"parsed_events": False, "parsed_streams": False, "parser": "enhanced_v0",
                      "note": "HELIUS_API_KEY is empty; using Enhanced Transactions and signature polling"}
        else:
            import httpx
            try:
                response = httpx.post(
                    "https://api-mainnet.helius-rpc.com/v1/parsed-events/transaction-history",
                    params={"api-key": key},
                    json={"address": "So11111111111111111111111111111111111111112", "limit": 1},
                    timeout=20,
                )
                status, body = response.status_code, response.text[:300]
            except Exception as exc:
                status, body = 0, str(exc)
            result = interpret_probe(status, body)
            result["parsed_streams"] = bool(result.get("parsed_events"))
        path = cfg.data_dir / "status" / "helius_capabilities.json"
        write_capabilities(path, result)
        print(result["note"])
        print(f"parser={result.get('parser')} parsed_events={result.get('parsed_events')}")
        return 0
    if a.command == "ml-train":
        from rugstat.ml.service import retrain_once
        result = retrain_once()
        print(result.get("reason") or result.get("version"))
        if result.get("metrics"):
            print(f"auc={result['metrics'].get('auc')} precision_top_decile={result['metrics'].get('precision_top_decile')}")
        return 0 if result.get("ok") or result.get("reason") else 1
    if a.command == "ml-status":
        from rugstat.common.config import load_config
        from rugstat.ml.infer import status_text
        print(status_text(load_config().data_dir / "ml"))
        return 0
    if a.command == "reconcile":
        from rugstat.common.config import ROOT
        from rugstat.matching.reference import load_seed_references
        rows = load_seed_references(ROOT / "data" / "seed")
        print(f"reference_rows={len(rows)} leaderboard_file={'present' if (ROOT / 'data' / 'seed' / 'pumpfun_leaderboard.csv').exists() else 'optional, not bundled'}")
        return 0
    if a.command == "wallets-status":
        from rugstat.common.config import load_config
        from rugstat.storage.base import open_storage
        from rugstat.wallets.seed import import_seed, wallet_status

        cfg = load_config()
        st = open_storage("backfill")
        seeded = import_seed(st)
        status = wallet_status(st, cfg.data_dir / "status")
        print(f"tracked={status['tracked']} with_trades={status['with_trades']} backfilled={status['backfilled']}")
        print(f"last_trade_ms={status['last_trade_ms']} tracker_subscribed={status['tracker_subscribed']}")
        print(f"seed_added={seeded['added']} seed_already_present={seeded['present']} seed_invalid={seeded['invalid']}")
        return 0
    if a.command == "backfill-wallets":
        from rugstat.backfill.runner import print_report, run_backfill

        print_report(run_backfill(days=a.days, wallet=a.wallet))
        return 0
    if a.command == "reset-paper":
        from rugstat.common.control import Controls
        from rugstat.storage.base import open_storage

        ctl = Controls(open_storage("ui"), ttl_s=0)
        cur = ctl.get("engine_run_id", "run-0001")
        n = int(cur.split("-")[1]) + 1 if "-" in cur else 2
        ctl.set("engine_run_id", f"run-{n:04d}", set_by="cli")
        print(f"engine_run_id {cur} -> run-{n:04d}")
        return 0
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())

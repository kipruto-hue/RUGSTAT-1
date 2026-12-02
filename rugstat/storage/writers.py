"""Writer identities: which process may write which tables.

The same matrix is enforced by Postgres roles (db/roles.sql, generated) and,
in CSV mode, by the storage layer itself.  Reads are unrestricted. Only the Rust trader writes live_trades/order_results;
the Test Engine (paper) can never write them (tested).
"""
WRITERS: dict[str, set[str]] = {
    "collector": {"coins", "snapshots", "coin_trades", "whale_trades", "rug_checks", "coin_events",
                  "trending", "sol_prices", "budget_usage"},
    "ingest": {"callout_events", "narrative_matches", "narrative_notes", "budget_usage"},
    "profiler": {"whale_profiles", "tracked_wallets", "discovery_candidates", "whale_trades", "coin_trades",
                 "budget_usage"},
    "backfill": {"whale_trades", "tracked_wallets", "budget_usage", "coins",
                 "wallet_coin_positions", "confluence_events", "wallet_reference", "ingest_watermarks"},
    "scorer": {"scores", "alerts"},
    "paper": {"paper_trades", "entry_rejections"},
    "exits": {"exit_signals"},
    "grader": {"hold_time_stats", "band_stats", "weights_versions", "gate_status", "score_labels"},
    "gatekeeper": {"order_requests"},
    "trader": {"live_trades", "order_results"},   # the Rust trader (P7, hard-locked)
    "ui": {"control"},
    # maintenance identities (CLI only)
    "admin": {"*"},
    "reader": set(),
}


def can_write(writer: str, table: str) -> bool:
    allowed = WRITERS.get(writer, set())
    return "*" in allowed or table in allowed

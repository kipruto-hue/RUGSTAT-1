"""Single schema source.

Every table's columns, types and keys are defined ONCE here.  The Postgres
migrations and the CSV headers are both generated from this registry, so the
two backends always carry identical columns - including ts_utc_ms + local_ts.
"""
from __future__ import annotations

from dataclasses import dataclass, field

SHARED = [
    ("ts_utc_ms", "bigint not null"),
    ("local_ts", "text not null"),
    ("local_hour", "smallint not null"),
    ("local_dow", "smallint not null"),
]


@dataclass
class Table:
    name: str
    columns: list[tuple[str, str]]
    key: list[str]                       # logical identity: upsert key / dedupe key
    pk: list[str] | None = None          # physical PK (defaults to key)
    uniques: list[list[str]] = field(default_factory=list)
    indexes: list[list[str]] = field(default_factory=list)
    partitioned: bool = False            # daily range partitions / hypertable on ts_utc_ms
    keyed: bool = False                  # rows get updated (CSV: append new version, latest wins)

    @property
    def all_columns(self) -> list[tuple[str, str]]:
        return self.columns + SHARED

    @property
    def column_names(self) -> list[str]:
        return [c for c, _ in self.all_columns]

    def col_type(self, col: str) -> str:
        for c, t in self.all_columns:
            if c == col:
                return t.split()[0].split("(")[0].lower()
        raise KeyError(col)


T: dict[str, Table] = {}


def _t(*args, **kw) -> Table:
    t = Table(*args, **kw)
    T[t.name] = t
    return t


# ---------------------------------------------------------------- core tables
_t("coins", [
    ("mint", "text not null"), ("name", "text"), ("ticker", "text"), ("creator", "text"),
    ("launch_utc_ms", "bigint"), ("creator_first_buy_sol", "numeric"), ("creator_first_buy_tokens", "numeric"),
    ("mint_authority_revoked", "boolean"), ("freeze_authority_revoked", "boolean"),
    ("token_program", "text"), ("bonding_curve", "text"), ("pool", "text"),
    ("graduated_utc_ms", "bigint"), ("metadata_uri", "text"), ("source", "text"),
    ("eval_tier", "smallint"), ("supply_tokens", "numeric"), ("decimals", "smallint"), ("description", "text"),
    ("crossed_10k_utc_ms", "bigint"), ("stage", "text"),
], key=["mint"], keyed=True, indexes=[["launch_utc_ms"], ["creator"]])

_t("snapshots", [
    ("id", "uuid not null"), ("mint", "text not null"), ("source", "text not null"),
    ("price_usd", "numeric"), ("price_sol", "numeric"), ("sol_usd", "numeric"), ("market_cap_usd", "numeric"),
    ("liquidity_usd", "numeric"), ("curve_real_sol", "numeric"),
    ("v_sol_in_curve", "numeric"), ("v_tokens_in_curve", "numeric"), ("curve_complete", "boolean"),
    ("buy_count_5m", "int"), ("sell_count_5m", "int"), ("buy_volume_usd_5m", "numeric"), ("sell_volume_usd_5m", "numeric"),
    ("volume_usd_5m", "numeric"), ("unique_buyers_10m", "int"), ("holder_count", "int"),
    ("price_change_5m_pct", "numeric"), ("price_change_1h_pct", "numeric"),
], key=["id"], pk=["id", "ts_utc_ms"], uniques=[["mint", "source", "ts_utc_ms"]],
   indexes=[["mint", "ts_utc_ms"]], partitioned=True)

_t("whale_trades", [
    ("id", "uuid not null"), ("signature", "text not null"),
    ("wallet", "text not null"), ("mint", "text not null"), ("side", "text not null"),
    ("sol_amount", "numeric"), ("token_amount", "numeric"), ("price_sol", "numeric"),
    ("mcap_at_trade_usd", "numeric"), ("block_utc_ms", "bigint"),
    ("is_callout", "boolean"), ("callout_event_id", "uuid"), ("position_id", "text"),
    ("hold_duration_seconds", "int"), ("realized_pnl_sol", "numeric"), ("fees_sol", "numeric"), ("source", "text"),
    ("slot", "bigint"), ("venue", "text"), ("quality", "text"), ("quality_reason", "text"), ("coin_age_s", "int"),
    ("mcap_at_entry", "numeric"), ("crossed_10k_utc_ms", "bigint"),
], key=["signature", "wallet", "mint"], uniques=[["signature", "wallet", "mint"]], keyed=True,
   indexes=[["wallet", "block_utc_ms"], ["mint", "block_utc_ms"]])

_t("whale_profiles", [
    ("wallet", "text not null"), ("as_of_date", "date not null"),
    ("label", "text"), ("x_handle", "text"), ("pumpfun_user_id", "text"),
    ("closed_positions_30d", "int"), ("avg_position_sol", "numeric"), ("median_position_sol", "numeric"),
    ("win_rate_after_fees", "numeric"), ("net_pnl_sol_30d", "numeric"),
    ("hold_win_p25_s", "int"), ("hold_win_p50_s", "int"), ("hold_win_p75_s", "int"),
    ("hold_loss_p25_s", "int"), ("hold_loss_p50_s", "int"), ("hold_loss_p75_s", "int"),
    ("median_entry_mcap_usd", "numeric"), ("median_entry_age_s", "int"),
    ("callout_count_30d", "int"), ("callout_frequency", "numeric"), ("callout_dump_rate", "numeric"),
    ("category", "text not null"), ("category_reason", "text"),
], key=["wallet", "as_of_date"], keyed=True)

_t("scores", [
    ("id", "uuid not null"), ("mint", "text not null"), ("eval_tier", "smallint"),
    ("gates_passed", "boolean"), ("failed_gate", "text"), ("gate_detail", "jsonb"),
    ("whale_signal", "numeric"), ("buy_pressure", "numeric"), ("early_structure", "numeric"),
    ("holder_spread", "numeric"), ("narrative_match", "numeric"), ("momentum", "numeric"), ("liquidity", "numeric"),
    ("callout_signal", "numeric"),
    ("total_score", "numeric"), ("weights_version", "text"), ("decision", "text"),
    ("mcap_at_score_usd", "numeric"), ("mcap_band", "text"), ("coin_age_s", "int"), ("price_sol", "numeric"),
    ("inputs", "jsonb"),
], key=["id"], pk=["id", "ts_utc_ms"], indexes=[["mint", "ts_utc_ms"], ["decision", "ts_utc_ms"]], partitioned=True)

_PAPER_COLS = [
    ("id", "uuid not null"), ("alert_id", "uuid"), ("engine_run_id", "text"),
    ("mint", "text not null"), ("side", "text not null"), ("size_sol", "numeric"), ("remaining_frac", "numeric"),
    ("status", "text not null"),
    ("entry_utc_ms", "bigint"), ("entry_price_sol", "numeric"), ("entry_mcap_usd", "numeric"),
    ("entry_slippage_pct", "numeric"), ("entry_fees_sol", "numeric"),
    ("exit_utc_ms", "bigint"), ("exit_price_sol", "numeric"), ("exit_mcap_usd", "numeric"),
    ("exit_slippage_pct", "numeric"), ("exit_fees_sol", "numeric"),
    ("pnl_sol_gross", "numeric"), ("pnl_sol_after_fees", "numeric"), ("pnl_pct_after_fees", "numeric"),
    ("peak_pct", "numeric"), ("hold_time_s", "int"),
    ("score_at_entry", "numeric"), ("all_rule_values", "jsonb"), ("weights_version", "text"),
    ("mcap_band", "text"), ("exit_reason", "text"), ("exit_plan", "jsonb"), ("trigger_wallets", "jsonb"),
    ("sizing", "jsonb"), ("fee_breakdown", "jsonb"), ("why", "text"),
]
_t("paper_trades", list(_PAPER_COLS), key=["id"], keyed=True, indexes=[["status", "entry_utc_ms"]])
_t("live_trades", list(_PAPER_COLS) + [
    ("order_request_id", "uuid"), ("wallet_pubkey", "text"), ("entry_tx", "text"), ("exit_tx", "text"), ("error", "text"),
], key=["id"], keyed=True, indexes=[["status", "entry_utc_ms"]])

_t("hold_time_stats", [
    ("id", "uuid not null"), ("as_of_date", "date not null"), ("mcap_band", "text not null"), ("cohort", "text not null"),
    ("n", "int"), ("p25_s", "int"), ("p50_s", "int"), ("p75_s", "int"), ("p90_s", "int"),
    ("time_to_rug_p25_s", "int"), ("time_to_rug_p50_s", "int"), ("exit_window_s", "int"),
], key=["as_of_date", "mcap_band", "cohort"], uniques=[["as_of_date", "mcap_band", "cohort"]], keyed=True)

_t("callout_events", [
    ("id", "uuid not null"), ("source", "text not null"), ("source_id", "text not null"),
    ("poster_wallet", "text"), ("poster_user_id", "text"), ("poster_x_handle", "text"),
    ("is_tracked", "boolean"), ("mint", "text"), ("ticker_raw", "text"), ("text", "text"),
    ("posted_utc_ms", "bigint"), ("matched_trade_id", "uuid"), ("trade_delta_s", "int"),
    ("author", "text"), ("position_usd", "numeric"), ("profit_multiple", "numeric"), ("profit_usd", "numeric"),
], key=["source", "source_id"], uniques=[["source", "source_id"]], keyed=True, indexes=[["mint", "posted_utc_ms"]])

# ---------------------------------------------------------- supporting tables
_t("rug_checks", [
    ("id", "uuid not null"), ("mint", "text not null"), ("rugcheck_score_norm", "numeric"), ("risks", "jsonb"),
    ("danger", "boolean"), ("report_missing", "boolean"), ("top_1_holder_pct", "numeric"), ("top_10_holder_pct", "numeric"),
    ("max_cluster_pct", "numeric"), ("insider_count", "int"), ("lp_locked_pct", "numeric"),
    ("mint_authority", "text"), ("freeze_authority", "text"), ("total_holders", "int"), ("source", "text"),
    ("holders", "jsonb"),
], key=["id"], indexes=[["mint", "ts_utc_ms"]])

_t("coin_events", [
    ("id", "uuid not null"), ("mint", "text not null"), ("kind", "text not null"), ("wallet", "text"),
    ("pct_of_holding", "numeric"), ("sol_amount", "numeric"), ("block_utc_ms", "bigint"), ("detail", "jsonb"),
], key=["id"], indexes=[["mint", "ts_utc_ms"]])

_t("coin_trades", [
    ("signature", "text not null"), ("mint", "text not null"), ("trader", "text"), ("side", "text"),
    ("sol_amount", "numeric"), ("token_amount", "numeric"), ("v_sol_in_curve", "numeric"), ("v_tokens_in_curve", "numeric"),
    ("mcap_sol", "numeric"), ("block_utc_ms", "bigint"), ("slot", "bigint"), ("source", "text"),
], key=["signature", "trader", "mint"], pk=["signature", "trader", "mint", "ts_utc_ms"],
   indexes=[["mint", "block_utc_ms"], ["trader", "block_utc_ms"]], partitioned=True)

_t("narrative_matches", [
    ("id", "uuid not null"), ("mint", "text not null"), ("keyword", "text"), ("source", "text"),
    ("source_account", "text"), ("source_post_id", "text"), ("source_utc_ms", "bigint"),
    ("time_delta_s", "int"), ("weight", "numeric"),
], key=["id"], indexes=[["mint", "ts_utc_ms"]])

_t("narrative_notes", [
    ("id", "uuid not null"), ("source", "text"), ("source_account", "text"), ("source_post_id", "text"),
    ("text", "text"), ("keywords", "jsonb"), ("source_utc_ms", "bigint"), ("weight", "numeric"),
], key=["id"])

_t("trending", [
    ("id", "uuid not null"), ("source", "text"), ("rank", "int"), ("mint", "text"), ("list_name", "text"), ("detail", "jsonb"),
], key=["id"], indexes=[["mint", "ts_utc_ms"]])

_t("tracked_wallets", [
    ("wallet", "text not null"), ("label", "text"), ("x_handle", "text"), ("pumpfun_user_id", "text"),
    ("source", "text"), ("active", "boolean"), ("added_utc_ms", "bigint"), ("note", "text"),
    ("last_signature", "text"), ("backfilled", "boolean"),
    ("backfill_before", "text"),
], key=["wallet"], keyed=True)

_t("discovery_candidates", [
    ("wallet", "text not null"), ("runners_14d", "int"), ("profitable_runners", "int"),
    ("first_seen_utc_ms", "bigint"), ("status", "text"), ("reason", "text"), ("runner_mints", "jsonb"),
], key=["wallet"], keyed=True)

_t("alerts", [
    ("alert_id", "uuid not null"), ("score_id", "uuid"), ("mint", "text"), ("tier", "text"),
    ("payload", "jsonb"), ("consumed_by_paper", "boolean"),
], key=["alert_id"])

_t("exit_signals", [
    ("signal_id", "uuid not null"), ("mint", "text"), ("position_kind", "text"), ("position_id", "uuid"),
    ("reason", "text"), ("payload", "jsonb"),
], key=["signal_id"])

_t("order_requests", [
    ("order_id", "uuid not null"), ("mint", "text"), ("action", "text"), ("payload", "jsonb"), ("status", "text"),
], key=["order_id"], keyed=True)

_t("order_results", [
    ("order_id", "uuid not null"), ("status", "text"), ("tx_signature", "text"), ("payload", "jsonb"),
], key=["order_id"], keyed=True)

_t("gate_status", [
    ("id", "uuid not null"), ("as_of_utc_ms", "bigint"), ("paper_trades_n", "int"), ("net_pnl_sol", "numeric"),
    ("worst_streak", "int"), ("weeks_stable", "int"), ("all_passed", "boolean"), ("detail", "jsonb"),
], key=["id"])

_t("control", [
    ("key", "text not null"), ("value", "text"), ("set_by", "text"),
], key=["key"], keyed=True)

_t("weights_versions", [
    ("version", "text not null"), ("weights", "jsonb"), ("source", "text"), ("metrics", "jsonb"), ("active", "boolean"),
], key=["version"], keyed=True)

_t("band_stats", [
    ("id", "uuid not null"), ("as_of_date", "date"), ("mcap_band", "text"), ("n", "int"), ("win_rate", "numeric"),
    ("avg_pnl_pct_after_fees", "numeric"), ("enabled", "boolean"),
], key=["as_of_date", "mcap_band"], uniques=[["as_of_date", "mcap_band"]], keyed=True)

_t("score_labels", [
    ("score_id", "uuid not null"), ("mint", "text"), ("score_utc_ms", "bigint"), ("price_sol_at_score", "numeric"),
    ("ret_30m", "numeric"), ("ret_1h", "numeric"), ("ret_24h", "numeric"), ("peak_1h", "numeric"),
    ("label", "smallint"), ("complete", "boolean"),
], key=["score_id"], keyed=True)

_t("sol_prices", [
    ("id", "uuid not null"), ("sol_usd", "numeric"), ("source", "text"),
], key=["id"])

_t("budget_usage", [
    ("id", "uuid not null"), ("provider", "text"), ("day_utc", "text"), ("requests", "int"),
    ("errors", "int"), ("rate_limited", "int"), ("cap", "int"),
], key=["id"])

_t("import_log", [
    ("file_path", "text not null"), ("sha256", "text not null"), ("table_name", "text"), ("rows", "int"),
    ("imported_utc_ms", "bigint"),
], key=["sha256"], keyed=True)


def table(name: str) -> Table:
    return T[name]


_t("wallet_coin_positions", [
    ("position_id", "text not null"), ("wallet", "text not null"), ("mint", "text not null"), ("round_no", "int"),
    ("first_buy_ms", "bigint"), ("first_buy_sig", "text"), ("entry_mcap_usd", "numeric"),
    ("buy_sol_total", "numeric"), ("sell_sol_total", "numeric"), ("buys_n", "int"), ("sells_n", "int"),
    ("hold_secs", "int"), ("realized_pnl_sol", "numeric"), ("net_multiple", "numeric"),
    ("status", "text"), ("confidence", "text"), ("flags", "text"),
], key=["position_id"], keyed=True, indexes=[["wallet"], ["mint"]])

_t("confluence_events", [
    ("mint", "text not null"), ("window_start_ms", "bigint not null"), ("wallets", "jsonb"),
    ("clusters_n", "int"), ("mcap_usd", "numeric"), ("acted", "boolean"), ("paper_trade_id", "text"),
], key=["mint", "window_start_ms"], keyed=True)

_t("wallet_reference", [
    ("wallet", "text not null"), ("source", "text not null"), ("window", "text not null"),
    ("profit_usd", "numeric"), ("win_rate", "numeric"), ("trades", "numeric"),
    ("collected_date", "text"), ("label", "text"),
], key=["wallet", "source", "window"], keyed=True)

_t("entry_rejections", [
    ("id", "uuid not null"), ("mint", "text"), ("reason", "text"), ("why", "text"), ("detail", "jsonb"),
], key=["id"], indexes=[["mint"], ["reason"]])

_t("ingest_watermarks", [
    ("wallet", "text not null"), ("last_sig", "text"), ("history_cursor", "text"), ("oldest_reached_ms", "bigint"),
], key=["wallet"], keyed=True)

# ------------------------------------------------------------- DDL generation
def _pg_type(t: str) -> str:
    return t


def ddl(name: str, *, partition: str = "native") -> list[str]:
    """Return CREATE statements for one table.

    partition: 'native' (PARTITION BY RANGE on ts_utc_ms), 'timescale' (plain
    table, converted to a hypertable afterwards) or 'none'.
    """
    t = T[name]
    cols = [f"  {c} {typ}" for c, typ in t.all_columns]
    pk = t.pk or t.key
    cols.append(f"  PRIMARY KEY ({', '.join(pk)})")
    for u in t.uniques:
        uu = list(u)
        if t.partitioned and partition != "none" and "ts_utc_ms" not in uu:
            uu.append("ts_utc_ms")
        cols.append(f"  UNIQUE ({', '.join(uu)})")
    tail = ""
    if t.partitioned and partition == "native":
        tail = " PARTITION BY RANGE (ts_utc_ms)"
    stmts = [f"CREATE TABLE IF NOT EXISTS {name} (\n" + ",\n".join(cols) + f"\n){tail}"]
    if t.partitioned and partition == "native":
        stmts.append(f"CREATE TABLE IF NOT EXISTS {name}_default PARTITION OF {name} DEFAULT")
    for idx in t.indexes:
        iname = f"ix_{name}_{'_'.join(idx)}"
        stmts.append(f"CREATE INDEX IF NOT EXISTS {iname} ON {name} ({', '.join(idx)})")
    for c, typ in t.all_columns:
        stmts.append(f"ALTER TABLE {name} ADD COLUMN IF NOT EXISTS {c} {typ}")
    return stmts


def conflict_target(name: str, partition: str = "native") -> list[str]:
    t = T[name]
    pk = list(t.pk or t.key)
    return pk

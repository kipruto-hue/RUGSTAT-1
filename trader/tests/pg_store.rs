//! Postgres integration test for the trader's SQL. Skipped unless RUGSTAT_TEST_PG_URL points to a
//! database migrated with `python -m rugstat db migrate`.
use rugstat_trader::store::{LiveTrade, PgStore, Store};
use rugstat_trader::time::now_ms;
use serde_json::json;

#[test]
fn pg_store_roundtrip() {
    let url = match std::env::var("RUGSTAT_TEST_PG_URL") { Ok(u) if !u.is_empty() => u, _ => { eprintln!("skipped"); return; } };
    let mut s = PgStore::connect(&url, 180).unwrap();
    // default: locked
    let l = s.lock_state().unwrap();
    assert!(!l.gate_all_passed && !l.live_enabled && l.live_size_sol == 0.0);
    let ts = now_ms();
    s.client.execute("INSERT INTO control (key, value, set_by, ts_utc_ms, local_ts, local_hour, local_dow) VALUES \
        ('live_enabled','true','test',$1,'x',0,1),('live_size_sol','0.05','test',$1,'x',0,1) ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value", &[&ts]).unwrap();
    s.client.execute("INSERT INTO gate_status (id, all_passed, paper_trades_n, ts_utc_ms, local_ts, local_hour, local_dow) VALUES \
        (gen_random_uuid(), true, 210, $1, 'x', 0, 1)", &[&ts]).unwrap();
    let l = s.lock_state().unwrap();
    assert!(l.gate_all_passed && l.gate_trades == 210 && l.live_enabled && (l.live_size_sol - 0.05).abs() < 1e-12);
    let oid = uuid::Uuid::now_v7().to_string();
    s.client.execute("INSERT INTO order_requests (order_id, mint, action, payload, status, ts_utc_ms, local_ts, local_hour, local_dow) \
        VALUES ($1::text::uuid, 'M', 'buy', $2::text::jsonb, 'new', $3, 'x', 0, 1)",
        &[&oid, &json!({"amount_sol": 0.05}).to_string(), &ts]).unwrap();
    let p = s.pending_orders().unwrap();
    assert_eq!(p.len(), 1);
    assert!((p[0].amount_sol - 0.05).abs() < 1e-12);
    s.write_result(&oid, "simulated", Some("sig"), &json!({"ok": true})).unwrap();
    assert!(s.has_result(&oid).unwrap());
    assert!(s.pending_orders().unwrap().is_empty());
    let t = LiveTrade { id: uuid::Uuid::now_v7().to_string(), order_request_id: oid.clone(), mint: "M".into(), size_sol: 0.05,
        status: "simulated".into(), wallet_pubkey: "PK".into(), entry_tx: Some("sig".into()), exit_tx: None,
        entry_utc_ms: ts, exit_utc_ms: None, exit_reason: None, error: None };
    s.upsert_trade(&t).unwrap();
    let open = s.open_trade("M").unwrap().unwrap();
    assert_eq!(open.id, t.id);
    let mut c = open.clone();
    c.status = "closed".into();
    s.upsert_trade(&c).unwrap();
    assert!(s.open_trade("M").unwrap().is_none());
}

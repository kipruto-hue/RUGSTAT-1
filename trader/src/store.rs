//! Storage access for the trader (Postgres only: live mode requires STORAGE=postgres).
//! Reads: gate_status, control, order_requests, live_trades. Writes: live_trades, order_results.
use crate::lock::LockState;
use crate::time::{now_ms, stamp};
use serde_json::Value;
use std::collections::HashMap;

#[derive(Clone, Debug)]
pub struct Order {
    pub order_id: String,
    pub mint: String,
    pub action: String, // buy | sell
    pub amount_sol: f64,
    pub sell_pct: f64,
    pub payload: Value,
    pub ts_utc_ms: i64,
}

#[derive(Clone, Debug)]
pub struct LiveTrade {
    pub id: String,
    pub order_request_id: String,
    pub mint: String,
    pub size_sol: f64,
    pub status: String,
    pub wallet_pubkey: String,
    pub entry_tx: Option<String>,
    pub exit_tx: Option<String>,
    pub entry_utc_ms: i64,
    pub exit_utc_ms: Option<i64>,
    pub exit_reason: Option<String>,
    pub error: Option<String>,
}

pub trait Store {
    fn lock_state(&mut self) -> Result<LockState, String>;
    fn pending_orders(&mut self) -> Result<Vec<Order>, String>;
    fn has_result(&mut self, order_id: &str) -> Result<bool, String>;
    fn write_result(&mut self, order_id: &str, status: &str, tx: Option<&str>, payload: &Value) -> Result<(), String>;
    fn open_trade(&mut self, mint: &str) -> Result<Option<LiveTrade>, String>;
    fn upsert_trade(&mut self, t: &LiveTrade) -> Result<(), String>;
}

fn jdecode(v: Option<String>) -> Value {
    v.and_then(|s| serde_json::from_str(&s).ok()).unwrap_or(Value::Null)
}

pub fn order_from_payload(order_id: String, mint: String, action: String, payload: Value, ts: i64) -> Order {
    let amount = payload.get("amount_sol").and_then(|v| v.as_f64()).unwrap_or(0.0);
    let pct = payload.get("sell_pct").and_then(|v| v.as_f64()).unwrap_or(100.0);
    Order { order_id, mint, action, amount_sol: amount, sell_pct: pct, payload, ts_utc_ms: ts }
}

// ----------------------------------------------------------------- Postgres
pub struct PgStore {
    pub client: postgres::Client,
    pub offset_min: i32,
}

impl PgStore {
    pub fn connect(url: &str, offset_min: i32) -> Result<Self, String> {
        let client = postgres::Client::connect(url, postgres::NoTls).map_err(|e| format!("db connect: {e}"))?;
        Ok(PgStore { client, offset_min })
    }
    fn control(&mut self) -> Result<HashMap<String, Value>, String> {
        let rows = self.client.query("SELECT key, value FROM control", &[]).map_err(|e| e.to_string())?;
        Ok(rows.iter().map(|r| (r.get::<_, String>(0), jdecode(r.get::<_, Option<String>>(1)))).collect())
    }
}

fn f(v: Option<&Value>) -> f64 {
    v.and_then(|x| x.as_f64().or_else(|| x.as_str().and_then(|s| s.parse().ok()))).unwrap_or(0.0)
}

impl Store for PgStore {
    fn lock_state(&mut self) -> Result<LockState, String> {
        let c = self.control()?;
        let g = self.client.query_opt(
            "SELECT all_passed, paper_trades_n FROM gate_status ORDER BY ts_utc_ms DESC LIMIT 1", &[])
            .map_err(|e| e.to_string())?;
        let (gp, gn) = g.map(|r| (r.get::<_, Option<bool>>(0).unwrap_or(false), r.get::<_, Option<i32>>(1).unwrap_or(0) as i64))
            .unwrap_or((false, 0));
        Ok(LockState {
            gate_all_passed: gp,
            gate_trades: gn,
            live_enabled: c.get("live_enabled").and_then(|v| v.as_bool()).unwrap_or(false),
            live_confirmed_ms: f(c.get("live_confirmed_utc_ms")) as i64,
            live_size_sol: f(c.get("live_size_sol")),
            live_max_size_sol: c.get("live_max_size_sol").map(|v| f(Some(v))).unwrap_or(0.25),
            keypair_present: false,
            now_ms: now_ms(),
        })
    }

    fn pending_orders(&mut self) -> Result<Vec<Order>, String> {
        let rows = self.client.query(
            "SELECT o.order_id::text, o.mint, o.action, o.payload::text, o.ts_utc_ms FROM order_requests o \
             LEFT JOIN order_results r ON r.order_id = o.order_id \
             WHERE r.order_id IS NULL AND o.ts_utc_ms > $1 ORDER BY o.ts_utc_ms", &[&(now_ms() - 120_000)])
            .map_err(|e| e.to_string())?;
        Ok(rows.iter().map(|r| order_from_payload(r.get(0), r.get::<_, Option<String>>(1).unwrap_or_default(),
            r.get::<_, Option<String>>(2).unwrap_or_default(), jdecode(r.get(3)), r.get(4))).collect())
    }

    fn has_result(&mut self, order_id: &str) -> Result<bool, String> {
        let r = self.client.query_opt("SELECT 1 FROM order_results WHERE order_id = $1::text::uuid", &[&order_id])
            .map_err(|e| e.to_string())?;
        Ok(r.is_some())
    }

    fn write_result(&mut self, order_id: &str, status: &str, tx: Option<&str>, payload: &Value) -> Result<(), String> {
        let ts = now_ms();
        let (lt, h, d) = stamp(ts, self.offset_min);
        self.client.execute(
            "INSERT INTO order_results (order_id, status, tx_signature, payload, ts_utc_ms, local_ts, local_hour, local_dow) \
             VALUES ($1::text::uuid, $2, $3, $4::text::jsonb, $5, $6, $7, $8) ON CONFLICT (order_id) DO NOTHING",
            &[&order_id, &status, &tx, &payload.to_string(), &ts, &lt, &h, &d]).map_err(|e| e.to_string())?;
        let _ = self.client.execute("SELECT pg_notify('order_results', $1)", &[&order_id]);
        Ok(())
    }

    fn open_trade(&mut self, mint: &str) -> Result<Option<LiveTrade>, String> {
        let r = self.client.query_opt(
            "SELECT id::text, order_request_id::text, mint, size_sol::float8, status, wallet_pubkey, entry_tx, entry_utc_ms \
             FROM live_trades WHERE mint = $1 AND status IN ('open','simulated') ORDER BY ts_utc_ms DESC LIMIT 1", &[&mint])
            .map_err(|e| e.to_string())?;
        Ok(r.map(|r| LiveTrade {
            id: r.get(0), order_request_id: r.get::<_, Option<String>>(1).unwrap_or_default(), mint: r.get(2),
            size_sol: r.get::<_, Option<f64>>(3).unwrap_or(0.0), status: r.get(4),
            wallet_pubkey: r.get::<_, Option<String>>(5).unwrap_or_default(), entry_tx: r.get(6),
            exit_tx: None, entry_utc_ms: r.get::<_, Option<i64>>(7).unwrap_or(0), exit_utc_ms: None, exit_reason: None, error: None,
        }))
    }

    fn upsert_trade(&mut self, t: &LiveTrade) -> Result<(), String> {
        let ts = now_ms();
        let (lt, h, d) = stamp(ts, self.offset_min);
        self.client.execute(
            "INSERT INTO live_trades (id, order_request_id, mint, side, size_sol, status, wallet_pubkey, entry_tx, exit_tx, \
             entry_utc_ms, exit_utc_ms, exit_reason, error, ts_utc_ms, local_ts, local_hour, local_dow) \
             VALUES ($1::text::uuid, NULLIF($2,'')::uuid, $3, 'long', $4::float8::numeric, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $16) \
             ON CONFLICT (id) DO UPDATE SET status = EXCLUDED.status, exit_tx = EXCLUDED.exit_tx, exit_utc_ms = EXCLUDED.exit_utc_ms, \
             exit_reason = EXCLUDED.exit_reason, error = EXCLUDED.error, ts_utc_ms = EXCLUDED.ts_utc_ms, local_ts = EXCLUDED.local_ts, \
             local_hour = EXCLUDED.local_hour, local_dow = EXCLUDED.local_dow",
            &[&t.id, &t.order_request_id, &t.mint, &t.size_sol, &t.status, &t.wallet_pubkey, &t.entry_tx, &t.exit_tx,
              &t.entry_utc_ms, &t.exit_utc_ms, &t.exit_reason, &t.error, &ts, &lt, &h, &d]).map_err(|e| e.to_string())?;
        Ok(())
    }
}

// ----------------------------------------------------------------- in-memory (tests)
#[derive(Default)]
pub struct MemStore {
    pub lock: LockState,
    pub orders: Vec<Order>,
    pub results: HashMap<String, (String, Option<String>, Value)>,
    pub trades: Vec<LiveTrade>,
}

impl Store for MemStore {
    fn lock_state(&mut self) -> Result<LockState, String> {
        let mut l = self.lock.clone();
        l.now_ms = now_ms();
        Ok(l)
    }
    fn pending_orders(&mut self) -> Result<Vec<Order>, String> {
        Ok(self.orders.iter().filter(|o| !self.results.contains_key(&o.order_id)).cloned().collect())
    }
    fn has_result(&mut self, order_id: &str) -> Result<bool, String> {
        Ok(self.results.contains_key(order_id))
    }
    fn write_result(&mut self, order_id: &str, status: &str, tx: Option<&str>, payload: &Value) -> Result<(), String> {
        self.results.entry(order_id.into()).or_insert((status.into(), tx.map(|s| s.into()), payload.clone()));
        Ok(())
    }
    fn open_trade(&mut self, mint: &str) -> Result<Option<LiveTrade>, String> {
        Ok(self.trades.iter().rev().find(|t| t.mint == mint && (t.status == "open" || t.status == "simulated")).cloned())
    }
    fn upsert_trade(&mut self, t: &LiveTrade) -> Result<(), String> {
        if let Some(x) = self.trades.iter_mut().find(|x| x.id == t.id) { *x = t.clone(); } else { self.trades.push(t.clone()); }
        Ok(())
    }
}

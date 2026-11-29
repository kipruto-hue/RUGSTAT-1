//! Executes one order_request: lock re-check -> PumpPortal Local tx -> local sign -> simulate (dry run) or send.
use crate::config::Config;
use crate::keypair::Keypair;
use crate::lock::{self, LockRules};
use crate::pumpportal::{build_tx, TradeRequest};
use crate::rpc;
use crate::store::{LiveTrade, Order, Store};
use crate::time::now_ms;
use crate::tx;
use serde_json::json;

pub struct Executor {
    pub cfg: Config,
    pub rules: LockRules,
    pub keypair: Option<Keypair>,
    pub client: reqwest::blocking::Client,
}

#[derive(Debug, PartialEq)]
pub enum Outcome {
    Skipped,
    Refused(Vec<String>),
    Simulated(String),
    Sent(String),
    Failed(String),
}

impl Executor {
    pub fn new(cfg: Config, keypair: Option<Keypair>) -> Self {
        let rules = LockRules { min_trades: cfg.min_trades, confirm_valid_ms: cfg.confirm_valid_ms, hard_cap_sol: cfg.hard_cap_sol };
        let client = reqwest::blocking::Client::builder().timeout(std::time::Duration::from_secs(15)).build().expect("http client");
        Executor { cfg, rules, keypair, client }
    }

    pub fn lock_check(&self, store: &mut dyn Store) -> Result<lock::LockState, Vec<String>> {
        let mut s = store.lock_state().map_err(|e| vec![e])?;
        s.keypair_present = self.keypair.is_some();
        lock::check(&s, &self.rules).map(|_| s)
    }

    pub fn process(&self, store: &mut dyn Store, o: &Order) -> Outcome {
        match store.has_result(&o.order_id) {
            Ok(true) => return Outcome::Skipped, // idempotency: each order executes at most once
            Err(e) => return Outcome::Failed(e),
            _ => {}
        }
        let refuse = |store: &mut dyn Store, why: Vec<String>| {
            let _ = store.write_result(&o.order_id, "refused", None, &json!({"schema": "order_result.v1", "reasons": why}));
            Outcome::Refused(why)
        };
        let kp = match &self.keypair { Some(k) => k, None => return refuse(store, vec!["no keypair loaded".into()]) };
        let (amount, open) = match o.action.as_str() {
            "buy" => {
                let s = match self.lock_check(store) { Ok(s) => s, Err(why) => return refuse(store, why) };
                if let Ok(Some(_)) = store.open_trade(&o.mint) {
                    return refuse(store, vec!["already holding this mint".into()]);
                }
                match lock::order_amount(o.amount_sol, &s, &self.rules) {
                    Some(a) => (format!("{a}"), None),
                    None => return refuse(store, vec!["amount is 0".into()]),
                }
            }
            "sell" => match store.open_trade(&o.mint) {
                Ok(Some(t)) => (format!("{}%", o.sell_pct.clamp(1.0, 100.0)), Some(t)),
                _ => return refuse(store, vec!["no open live position for this mint".into()]),
            },
            other => return refuse(store, vec![format!("unknown action {other}")]),
        };
        let req = TradeRequest {
            public_key: kp.pubkey_b58(), action: o.action.clone(), mint: o.mint.clone(), amount: amount.clone(),
            denominated_in_sol: if o.action == "buy" { "true".into() } else { "false".into() },
            slippage: self.cfg.slippage_pct, priority_fee: self.cfg.priority_fee_sol, pool: "auto".into(),
        };
        let result = build_tx(&self.client, &self.cfg.pumpportal_url, &req)
            .and_then(|raw| tx::sign(&raw, &kp.signing))
            .and_then(|signed| {
                let sig = rpc::first_signature(&signed).unwrap_or_default();
                if self.cfg.dry_run {
                    let sim = rpc::simulate(&self.client, &self.cfg.rpc_url, &signed)?;
                    if sim.get("value").and_then(|v| v.get("err")).map(|e| !e.is_null()).unwrap_or(false) {
                        return Err(format!("simulation error: {}", sim["value"]["err"]));
                    }
                    Ok((true, sig))
                } else {
                    rpc::send(&self.client, &self.cfg.rpc_url, &signed).map(|s| (false, s))
                }
            });
        let now = now_ms();
        match result {
            Ok((dry, sig)) => {
                let status = if dry { "simulated" } else { "sent" };
                let _ = store.write_result(&o.order_id, status, Some(&sig),
                    &json!({"schema": "order_result.v1", "amount": amount, "dry_run": dry, "action": o.action}));
                if o.action == "buy" {
                    let _ = store.upsert_trade(&LiveTrade {
                        id: uuid::Uuid::now_v7().to_string(), order_request_id: o.order_id.clone(), mint: o.mint.clone(),
                        size_sol: amount.parse().unwrap_or(0.0), status: if dry { "simulated".into() } else { "open".into() },
                        wallet_pubkey: kp.pubkey_b58(), entry_tx: Some(sig.clone()), exit_tx: None, entry_utc_ms: now,
                        exit_utc_ms: None, exit_reason: None, error: None,
                    });
                } else if let Some(mut t) = open {
                    if o.sell_pct >= 99.9 {
                        t.status = "closed".into();
                        t.exit_utc_ms = Some(now);
                    }
                    t.exit_tx = Some(sig.clone());
                    t.exit_reason = o.payload.get("reason").and_then(|v| v.as_str()).map(|s| s.to_string());
                    let _ = store.upsert_trade(&t);
                }
                if dry { Outcome::Simulated(sig) } else { Outcome::Sent(sig) }
            }
            Err(e) => {
                let _ = store.write_result(&o.order_id, "failed", None, &json!({"schema": "order_result.v1", "error": e}));
                Outcome::Failed(e)
            }
        }
    }
}

//! Trader tests. All network calls go to a local mock HTTP server; no real endpoint, wallet or key is used.
//! The signing key below is a throwaway test key derived from a constant seed; it holds nothing.
use ed25519_dalek::{SigningKey, Verifier, Signature};
use rugstat_trader::config::Config;
use rugstat_trader::executor::{Executor, Outcome};
use rugstat_trader::keypair::{self, Keypair};
use rugstat_trader::lock::{self, LockRules, LockState};
use rugstat_trader::store::{order_from_payload, MemStore, Store};
use rugstat_trader::time::now_ms;
use rugstat_trader::tx;
use serde_json::json;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpListener;
use std::sync::{Arc, Mutex};

fn test_key() -> SigningKey { SigningKey::from_bytes(&[7u8; 32]) }

fn unsigned_tx(payer: [u8; 32], versioned: bool) -> Vec<u8> {
    let mut m = Vec::new();
    if versioned { m.push(0x80); }
    m.extend_from_slice(&[1, 0, 1]);
    m.push(2);
    m.extend_from_slice(&payer);
    m.extend_from_slice(&[9u8; 32]);
    m.extend_from_slice(&[5u8; 32]); // blockhash
    m.push(0); // no instructions
    if versioned { m.push(0); }
    let mut t = vec![1u8];
    t.extend_from_slice(&[0u8; 64]);
    t.extend_from_slice(&m);
    t
}

struct Mock { url: String, requests: Arc<Mutex<Vec<(String, String)>>> }

fn mock(payer: [u8; 32]) -> Mock {
    let l = TcpListener::bind("127.0.0.1:0").unwrap();
    let url = format!("http://{}", l.local_addr().unwrap());
    let reqs = Arc::new(Mutex::new(Vec::new()));
    let r2 = reqs.clone();
    std::thread::spawn(move || {
        for s in l.incoming() {
            let mut s = match s { Ok(s) => s, Err(_) => continue };
            let mut rd = BufReader::new(s.try_clone().unwrap());
            let mut line = String::new();
            rd.read_line(&mut line).unwrap();
            let path = line.split_whitespace().nth(1).unwrap_or("").to_string();
            let mut len = 0usize;
            loop {
                let mut h = String::new();
                rd.read_line(&mut h).unwrap();
                if h == "\r\n" || h.is_empty() { break; }
                if h.to_lowercase().starts_with("content-length:") { len = h[15..].trim().parse().unwrap(); }
            }
            let mut body = vec![0u8; len];
            rd.read_exact(&mut body).unwrap();
            let body = String::from_utf8_lossy(&body).to_string();
            r2.lock().unwrap().push((path.clone(), body.clone()));
            let (ctype, out): (&str, Vec<u8>) = if path.starts_with("/api/trade-local") {
                ("application/octet-stream", unsigned_tx(payer, true))
            } else if body.contains("sendTransaction") {
                ("application/json", br#"{"jsonrpc":"2.0","id":1,"result":"MockSig111"}"#.to_vec())
            } else {
                ("application/json", br#"{"jsonrpc":"2.0","id":1,"result":{"value":{"err":null,"logs":[]}}}"#.to_vec())
            };
            let _ = write!(s, "HTTP/1.1 200 OK\r\nContent-Type: {ctype}\r\nContent-Length: {}\r\nConnection: close\r\n\r\n", out.len());
            let _ = s.write_all(&out);
        }
    });
    Mock { url, requests: reqs }
}

fn rules() -> LockRules { LockRules { min_trades: 200, confirm_valid_ms: 24 * 3_600_000, hard_cap_sol: 0.25 } }

fn unlocked() -> LockState {
    LockState { gate_all_passed: true, gate_trades: 212, live_enabled: true, live_confirmed_ms: now_ms() - 1000,
                live_size_sol: 0.1, live_max_size_sol: 0.25, keypair_present: true, now_ms: now_ms() }
}

fn cfg(m: &Mock, dry: bool) -> Config {
    let mut c = Config::from_env();
    c.pumpportal_url = format!("{}/api/trade-local", m.url);
    c.rpc_url = format!("{}/rpc", m.url);
    c.dry_run = dry;
    c.hard_cap_sol = 0.25;
    c
}

fn order(id: &str, action: &str, amount: f64) -> rugstat_trader::store::Order {
    order_from_payload(id.into(), "MintAAA111".into(), action.into(), json!({"amount_sol": amount, "sell_pct": 100.0}), now_ms())
}

// ------------------------------------------------------------------ lock
#[test]
fn lock_passes_only_when_everything_holds() {
    assert!(lock::check(&unlocked(), &rules()).is_ok());
}

#[test]
fn lock_refuses_each_condition() {
    let cases: Vec<Box<dyn Fn(&mut LockState)>> = vec![
        Box::new(|s| s.gate_all_passed = false),
        Box::new(|s| s.gate_trades = 199),
        Box::new(|s| s.live_enabled = false),
        Box::new(|s| s.live_confirmed_ms = 0),
        Box::new(|s| s.live_confirmed_ms = now_ms() - 25 * 3_600_000),
        Box::new(|s| s.live_size_sol = 0.0),
        Box::new(|s| s.live_size_sol = 0.3),
        Box::new(|s| s.keypair_present = false),
    ];
    for (i, f) in cases.iter().enumerate() {
        let mut s = unlocked();
        f(&mut s);
        assert!(lock::check(&s, &rules()).is_err(), "case {i} should be refused");
    }
}

#[test]
fn default_state_is_locked() {
    let s = LockState { now_ms: now_ms(), ..Default::default() };
    let why = lock::check(&s, &rules()).unwrap_err();
    assert!(why.iter().any(|w| w.contains("live_size_sol is 0")));
}

#[test]
fn order_amount_is_capped() {
    let s = unlocked();
    assert_eq!(lock::order_amount(5.0, &s, &rules()), Some(0.1));
    let mut s2 = unlocked();
    s2.live_size_sol = 0.0;
    assert_eq!(lock::order_amount(5.0, &s2, &rules()), None);
}

// ------------------------------------------------------------------ signing
#[test]
fn signs_legacy_and_v0_and_verifies() {
    let k = test_key();
    for v in [false, true] {
        let raw = unsigned_tx(k.verifying_key().to_bytes(), v);
        let signed = tx::sign(&raw, &k).unwrap();
        let sig = Signature::from_slice(&signed[1..65]).unwrap();
        k.verifying_key().verify(&signed[65..], &sig).unwrap();
    }
}

#[test]
fn refuses_to_sign_for_other_payer() {
    let raw = unsigned_tx([3u8; 32], false);
    assert!(tx::sign(&raw, &test_key()).is_err());
}

// ------------------------------------------------------------------ keypair file
fn write_keyfile(dir: &std::path::Path) -> std::path::PathBuf {
    let k = test_key();
    let mut bytes = k.to_bytes().to_vec();
    bytes.extend_from_slice(&k.verifying_key().to_bytes());
    let p = dir.join("test-keypair.json");
    std::fs::write(&p, serde_json::to_string(&bytes).unwrap()).unwrap();
    p
}

#[test]
fn keypair_loads_from_outside_repo_and_refuses_inside() {
    let base = std::env::temp_dir().join(format!("rs-kp-{}", now_ms()));
    let repo = base.join("repo");
    std::fs::create_dir_all(&repo).unwrap();
    let outside = write_keyfile(&base);
    let kp = keypair::load(&outside, Some(&repo)).unwrap();
    assert_eq!(kp.pubkey_bytes(), test_key().verifying_key().to_bytes());
    let inside = write_keyfile(&repo);
    assert!(keypair::load(&inside, Some(&repo)).is_err());
    std::fs::remove_dir_all(&base).unwrap();
}

// ------------------------------------------------------------------ executor against the mock endpoint
#[test]
fn locked_trader_never_calls_pumpportal() {
    let k = test_key();
    let m = mock(k.verifying_key().to_bytes());
    let ex = Executor::new(cfg(&m, true), Some(Keypair { signing: k }));
    let mut st = MemStore::default(); // default lock state = everything off, size 0
    let out = ex.process(&mut st, &order("00000000-0000-7000-8000-000000000001", "buy", 0.1));
    assert!(matches!(out, Outcome::Refused(_)));
    assert!(m.requests.lock().unwrap().is_empty());
    assert_eq!(st.results.values().next().unwrap().0, "refused");
}

#[test]
fn unlocked_buy_dry_run_simulates_and_is_idempotent() {
    let k = test_key();
    let pk = k.verifying_key().to_bytes();
    let m = mock(pk);
    let ex = Executor::new(cfg(&m, true), Some(Keypair { signing: k }));
    let mut st = MemStore { lock: unlocked(), ..Default::default() };
    let o = order("00000000-0000-7000-8000-000000000002", "buy", 9.0);
    let out = ex.process(&mut st, &o);
    assert!(matches!(out, Outcome::Simulated(_)), "{out:?}");
    {
        let reqs = m.requests.lock().unwrap();
        assert!(reqs[0].0.starts_with("/api/trade-local"));
        let body: serde_json::Value = serde_json::from_str(&reqs[0].1).unwrap();
        assert_eq!(body["amount"], "0.1"); // capped to live_size_sol
        assert_eq!(body["publicKey"], bs58::encode(pk).into_string());
        assert_eq!(body["action"], "buy");
        assert!(reqs[1].1.contains("simulateTransaction"));
        assert!(!reqs.iter().any(|r| r.1.contains("sendTransaction")));
    }
    assert_eq!(st.trades.len(), 1);
    assert_eq!(st.trades[0].status, "simulated");
    assert_eq!(ex.process(&mut st, &o), Outcome::Skipped);
    // sell closes the position
    let s = order("00000000-0000-7000-8000-000000000003", "sell", 0.0);
    assert!(matches!(ex.process(&mut st, &s), Outcome::Simulated(_)));
    assert_eq!(st.trades[0].status, "closed");
}

#[test]
fn sell_without_position_is_refused() {
    let k = test_key();
    let m = mock(k.verifying_key().to_bytes());
    let ex = Executor::new(cfg(&m, true), Some(Keypair { signing: k }));
    let mut st = MemStore { lock: unlocked(), ..Default::default() };
    assert!(matches!(ex.process(&mut st, &order("00000000-0000-7000-8000-000000000004", "sell", 0.0)), Outcome::Refused(_)));
}

#[test]
fn live_send_uses_send_transaction_on_mock() {
    let k = test_key();
    let m = mock(k.verifying_key().to_bytes());
    let ex = Executor::new(cfg(&m, false), Some(Keypair { signing: k }));
    let mut st = MemStore { lock: unlocked(), ..Default::default() };
    let out = ex.process(&mut st, &order("00000000-0000-7000-8000-000000000005", "buy", 0.05));
    assert_eq!(out, Outcome::Sent("MockSig111".into()));
    assert_eq!(st.trades[0].status, "open");
    assert!(st.pending_orders().unwrap().is_empty());
}

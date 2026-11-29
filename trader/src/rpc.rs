//! Solana JSON-RPC: simulateTransaction (dry run, default) and sendTransaction.
use base64::Engine;
use serde_json::{json, Value};

pub fn call(client: &reqwest::blocking::Client, url: &str, method: &str, params: Value) -> Result<Value, String> {
    let body = json!({"jsonrpc": "2.0", "id": 1, "method": method, "params": params});
    let v: Value = client.post(url).json(&body).send().map_err(|e| format!("rpc: {e}"))?
        .json().map_err(|e| format!("rpc json: {e}"))?;
    if let Some(err) = v.get("error") {
        return Err(format!("rpc {method}: {err}"));
    }
    Ok(v.get("result").cloned().unwrap_or(Value::Null))
}

pub fn simulate(client: &reqwest::blocking::Client, url: &str, tx: &[u8]) -> Result<Value, String> {
    let b64 = base64::engine::general_purpose::STANDARD.encode(tx);
    call(client, url, "simulateTransaction", json!([b64, {"encoding": "base64", "sigVerify": true, "commitment": "processed"}]))
}

pub fn send(client: &reqwest::blocking::Client, url: &str, tx: &[u8]) -> Result<String, String> {
    let b64 = base64::engine::general_purpose::STANDARD.encode(tx);
    let r = call(client, url, "sendTransaction", json!([b64, {"encoding": "base64", "skipPreflight": false, "maxRetries": 3}]))?;
    r.as_str().map(|s| s.to_string()).ok_or_else(|| "sendTransaction returned no signature".into())
}

/// Signature of a signed transaction (first signature, base58) - used for idempotency logs.
pub fn first_signature(tx: &[u8]) -> Option<String> {
    let (n, used) = crate::tx::shortvec(tx).ok()?;
    if n == 0 || tx.len() < used + 64 { return None; }
    Some(bs58::encode(&tx[used..used + 64]).into_string())
}

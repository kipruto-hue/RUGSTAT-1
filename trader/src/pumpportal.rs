//! PumpPortal Local Transaction API: returns an unsigned serialized transaction we sign locally.
//! Docs: https://pumpportal.fun/local-trading-api/trading-api (0.5% fee per trade).
use serde::Serialize;

#[derive(Serialize, Debug, Clone)]
#[serde(rename_all = "camelCase")]
pub struct TradeRequest {
    pub public_key: String,
    pub action: String,        // "buy" | "sell"
    pub mint: String,
    pub amount: String,        // SOL amount for buys, or "100%" for sells
    pub denominated_in_sol: String, // "true" | "false"
    pub slippage: f64,         // percent
    pub priority_fee: f64,     // SOL
    pub pool: String,          // "auto"
}

pub fn build_tx(client: &reqwest::blocking::Client, url: &str, req: &TradeRequest) -> Result<Vec<u8>, String> {
    let resp = client.post(url).json(req).send().map_err(|e| format!("pumpportal: {e}"))?;
    let status = resp.status();
    let body = resp.bytes().map_err(|e| format!("pumpportal body: {e}"))?;
    if !status.is_success() {
        return Err(format!("pumpportal HTTP {}: {}", status.as_u16(), String::from_utf8_lossy(&body[..body.len().min(200)])));
    }
    if body.len() < 64 {
        return Err("pumpportal returned no transaction".into());
    }
    Ok(body.to_vec())
}

//! Trader configuration from environment variables (.env is loaded by the launcher or shell).
use std::path::PathBuf;

#[derive(Clone, Debug)]
pub struct Config {
    pub database_url: String,
    /// Local keypair file chosen by the user. NEVER inside the repo; never committed.
    pub keypair_path: Option<PathBuf>,
    pub pumpportal_url: String,
    pub rpc_url: String,
    pub dry_run: bool,
    /// Absolute cap compiled into the trader; DB max is also enforced (the lower wins).
    pub hard_cap_sol: f64,
    pub slippage_pct: f64,
    pub priority_fee_sol: f64,
    pub utc_offset_min: i32,
    pub min_trades: i64,
    pub confirm_valid_ms: i64,
    pub poll_ms: u64,
}

fn env(k: &str) -> Option<String> {
    std::env::var(k).ok().filter(|v| !v.trim().is_empty())
}

impl Config {
    pub fn from_env() -> Self {
        Config {
            database_url: env("DATABASE_URL").unwrap_or_default(),
            keypair_path: env("RUGSTAT_KEYPAIR_PATH").map(PathBuf::from),
            pumpportal_url: env("PUMPPORTAL_LOCAL_URL").unwrap_or_else(|| "https://pumpportal.fun/api/trade-local".into()),
            rpc_url: env("SOLANA_RPC_URL").unwrap_or_else(|| {
                env("HELIUS_API_KEY")
                    .map(|k| format!("https://mainnet.helius-rpc.com/?api-key={k}"))
                    .unwrap_or_else(|| "https://api.mainnet.solana.com".into())
            }),
            dry_run: env("RUGSTAT_DRY_RUN").map(|v| v != "false" && v != "0").unwrap_or(true),
            hard_cap_sol: env("RUGSTAT_HARD_CAP_SOL").and_then(|v| v.parse().ok()).unwrap_or(0.25),
            slippage_pct: env("RUGSTAT_SLIPPAGE_PCT").and_then(|v| v.parse().ok()).unwrap_or(15.0),
            priority_fee_sol: env("RUGSTAT_PRIORITY_FEE_SOL").and_then(|v| v.parse().ok()).unwrap_or(0.0005),
            utc_offset_min: env("RUGSTAT_UTC_OFFSET_MIN").and_then(|v| v.parse().ok()).unwrap_or(180),
            min_trades: 200,
            confirm_valid_ms: 24 * 3_600_000,
            poll_ms: 1000,
        }
    }
}

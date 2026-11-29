//! rugstat-trader: HARD-LOCKED live executor.
//!
//! Refuses to start unless ALL hold (read from Postgres every loop):
//!   * latest gate_status.all_passed = true with >= 200 paper trades
//!   * control.live_enabled = true
//!   * control.live_confirmed_utc_ms within 24 h (typed confirmation on the dashboard /live page)
//!   * control.live_size_sol > 0 (default 0) and <= max size (DB max and compiled hard cap)
//!   * a keypair file at RUGSTAT_KEYPAIR_PATH, outside the repository
//! Dry run (simulateTransaction) is the default; set RUGSTAT_DRY_RUN=false to send.
use rugstat_trader::{config::Config, executor::Executor, keypair, store::{PgStore, Store}};
use std::path::PathBuf;

fn main() {
    let cfg = Config::from_env();
    if cfg.database_url.is_empty() {
        eprintln!("REFUSED: DATABASE_URL not set. Live mode requires STORAGE=postgres.");
        std::process::exit(2);
    }
    let repo_root: Option<PathBuf> = std::env::current_dir().ok().map(|d| if d.ends_with("trader") { d.parent().unwrap().to_path_buf() } else { d });
    let kp = match &cfg.keypair_path {
        Some(p) => match keypair::load(p, repo_root.as_deref()) {
            Ok(k) => Some(k),
            Err(e) => { eprintln!("REFUSED: {e}"); std::process::exit(2); }
        },
        None => None,
    };
    let mut store = match PgStore::connect(&cfg.database_url, cfg.utc_offset_min) {
        Ok(s) => s,
        Err(e) => { eprintln!("REFUSED: {e}"); std::process::exit(2); }
    };
    let ex = Executor::new(cfg.clone(), kp);
    if let Err(why) = ex.lock_check(&mut store) {
        eprintln!("REFUSED: live trading is locked:");
        for w in why { eprintln!("  - {w}"); }
        std::process::exit(2);
    }
    println!("rugstat-trader running (dry_run={}) wallet={}", cfg.dry_run,
             ex.keypair.as_ref().map(|k| k.pubkey_b58()).unwrap_or_default());
    loop {
        // Stop as soon as the lock fails (e.g. live disabled on the dashboard); pending sells are processed first.
        let locked = ex.lock_check(&mut store).err();
        match store.pending_orders() {
            Ok(orders) => for o in orders {
                if locked.is_some() && o.action == "buy" { continue; }
                let out = ex.process(&mut store, &o);
                println!("order {} {} {} -> {:?}", o.order_id, o.action, o.mint, out);
            },
            Err(e) => eprintln!("db: {e}"),
        }
        if let Some(why) = locked {
            eprintln!("lock failed, stopping: {why:?}");
            std::process::exit(3);
        }
        std::thread::sleep(std::time::Duration::from_millis(cfg.poll_ms));
    }
}

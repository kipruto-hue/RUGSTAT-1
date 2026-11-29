//! The hard lock. Every condition must hold, or the trader refuses to start / refuses the order.
#[derive(Clone, Debug, Default)]
pub struct LockState {
    /// latest gate_status.all_passed from the DB (Grader)
    pub gate_all_passed: bool,
    pub gate_trades: i64,
    /// control.live_enabled (dashboard)
    pub live_enabled: bool,
    /// control.live_confirmed_utc_ms (dashboard typed confirmation)
    pub live_confirmed_ms: i64,
    /// control.live_size_sol (default 0 = locked)
    pub live_size_sol: f64,
    /// control.live_max_size_sol
    pub live_max_size_sol: f64,
    pub keypair_present: bool,
    pub now_ms: i64,
}

#[derive(Clone, Debug)]
pub struct LockRules {
    pub min_trades: i64,
    pub confirm_valid_ms: i64,
    pub hard_cap_sol: f64,
}

/// Returns Ok(()) only when every lock passes; otherwise every failing reason.
pub fn check(s: &LockState, r: &LockRules) -> Result<(), Vec<String>> {
    let mut why = Vec::new();
    if !s.gate_all_passed {
        why.push("paper gates not passed (gate_status.all_passed = false)".into());
    }
    if s.gate_trades < r.min_trades {
        why.push(format!("only {} completed paper trades (need >= {})", s.gate_trades, r.min_trades));
    }
    if !s.live_enabled {
        why.push("control.live_enabled is false".into());
    }
    if s.live_confirmed_ms <= 0 || s.now_ms - s.live_confirmed_ms > r.confirm_valid_ms {
        why.push("no fresh dashboard confirmation (confirm on /live, valid 24 h)".into());
    }
    if !(s.live_size_sol > 0.0) {
        why.push("live_size_sol is 0 (locked)".into());
    }
    let cap = s.live_max_size_sol.min(r.hard_cap_sol);
    if s.live_size_sol > cap {
        why.push(format!("live_size_sol {} exceeds max {}", s.live_size_sol, cap));
    }
    if !s.keypair_present {
        why.push("no keypair file at RUGSTAT_KEYPAIR_PATH".into());
    }
    if why.is_empty() { Ok(()) } else { Err(why) }
}

/// Amount actually sent for a buy: never above live_size, DB max or the compiled hard cap.
pub fn order_amount(requested: f64, s: &LockState, r: &LockRules) -> Option<f64> {
    let cap = s.live_size_sol.min(s.live_max_size_sol).min(r.hard_cap_sol);
    let amt = requested.min(cap);
    if amt > 0.0 && amt.is_finite() { Some(amt) } else { None }
}

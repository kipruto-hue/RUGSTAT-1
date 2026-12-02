"""Plain-English reasons stored on trades and shown on the alert feed."""
from __future__ import annotations


def entry_why(*, score, threshold, mcap, momentum: dict, move_pct: float, hurdle: float,
              sizing: dict, values: dict | None, weights: dict | None) -> str:
    parts = []
    if values and weights:
        fired = []
        for key, value in values.items():
            if value is None:
                continue
            weight = float(weights.get(key, 0) or 0)
            if weight <= 0:
                continue
            fired.append(f"{key.replace('_', ' ')} {float(value):.2f} (weight {weight:g})")
        if fired:
            parts.append("Signals: " + "; ".join(fired) + ".")
    score_txt = "n/a" if score is None else f"{float(score):.1f}"
    thr_txt = "n/a" if threshold is None else f"{float(threshold):.0f}"
    mcap_txt = "unknown" if mcap is None else f"${float(mcap):,.0f}"
    change = momentum.get("price_change_5m_pct")
    ratio = momentum.get("buy_ratio")
    parts.append(f"Score {score_txt} vs paper threshold {thr_txt}. Market cap {mcap_txt}.")
    parts.append(
        f"Momentum: 5m change {('n/a' if change is None else format(change, '.1f') + '%')}, "
        f"buy ratio {('n/a' if ratio is None else format(ratio, '.2f'))}, "
        f"volume rising={bool(momentum.get('volume_rising'))}."
    )
    parts.append(f"Fee edge: expected move {move_pct:.1f}% vs hurdle {hurdle:.1f}% (net of round-trip fees).")
    pct = sizing.get("size_pct")
    mode = sizing.get("mode") or "conviction"
    pct_txt = "n/a" if pct is None else f"{float(pct) * 100:.1f}%"
    parts.append(f"Size: {mode} {pct_txt} of equity, binding {sizing.get('binding') or 'none'}.")
    if sizing.get("ml_mode"):
        parts.append(
            f"Model {sizing.get('ml_mode')}: probability {sizing.get('ml_prob')}, "
            f"shadow size {sizing.get('shadow_size_pct')}."
        )
    return " ".join(parts)


def exit_why(reason: str, *, pnl_pct, hold_s, buy_ratio, peak_pct, mfe, mae) -> str:
    bits = [f"Exit {reason}."]
    if pnl_pct is not None:
        bits.append(f"Net move {float(pnl_pct):.1f}% after fees.")
    if hold_s is not None:
        bits.append(f"Held {int(hold_s)}s.")
    if peak_pct is not None:
        bits.append(f"Peak {float(peak_pct):.1f}%.")
    if mfe is not None or mae is not None:
        bits.append(f"MFE {mfe if mfe is not None else 'n/a'}%, MAE {mae if mae is not None else 'n/a'}%.")
    if buy_ratio is not None:
        bits.append(f"Buy ratio {float(buy_ratio):.2f}.")
    labels = {
        "stop_loss": "Price fell through the stop.",
        "take_profit": "Staged take-profit sold part of the position.",
        "trailing_stop": "Trailing stop sold the rest after the peak.",
        "fail_exit": "Buy pressure died while the trade was not ahead.",
        "time_window": "Max hold elapsed and the coin was no longer trending hard enough to extend.",
        "confluence_exit": "The quality traders who formed the confluence buy sold.",
        "whale_exit": "A trigger wallet sold through the whale-exit line.",
        "momentum_fade": "Price rolled over and buyers faded.",
    }
    if reason in labels:
        bits.append(labels[reason])
    return " ".join(bits)

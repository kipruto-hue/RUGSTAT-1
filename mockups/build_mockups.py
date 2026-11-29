"""Write static RUGSTAT screen mockups. Sample figures only."""
from __future__ import annotations

import math
import random
from pathlib import Path

OUT = Path(__file__).resolve().parent

NAV = [
    ("Watch", [
        ("live-feed.html", "Live Feed"),
        ("coin-screen.html", "Coin Screen"),
        ("paper.html", "Paper P&L"),
    ]),
    ("Research", [
        ("timing-lab.html", "Timing Lab"),
        ("tracked-traders.html", "Tracked Traders"),
        ("#", "Wallets"),
        ("#", "Stats"),
        ("#", "Weights"),
    ]),
    ("System", [
        ("#", "Settings"),
        ("#", "Live", True),
    ]),
]


def shell(active: str, body: str, title: str) -> str:
    groups = []
    for label, items in NAV:
        links = []
        for item in items:
            href, name = item[0], item[1]
            locked = len(item) > 2
            cls = "active" if name == active or (active == "Trader" and name == "Tracked Traders") else ""
            lock = '<span class="lock">LOCK</span>' if locked else ""
            links.append(f'<a class="{cls}" href="{href}">{name}{lock}</a>')
        groups.append(f'<div class="nav-label">{label}</div>' + "".join(links))
    return f"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8"><title>RUGSTAT — {title}</title>
<link rel="stylesheet" href="terminal.css">
</head><body>
<div class="app">
  <aside class="side">
    <div class="brand"><div class="mark">R</div><div><b>RUGSTAT</b><span>Paper terminal</span></div></div>
    <nav class="nav">{"".join(groups)}</nav>
    <div class="side-foot">127.0.0.1:8790<br>Africa/Nairobi</div>
  </aside>
  <header class="top">
    <div class="stat"><span class="dot"></span> Collector up</div>
    <div class="stat">Last event <b class="mono" style="color:#f5f5f5">2m ago</b></div>
    <span class="pill">RUNNING</span>
    <div class="stat">Today paper <span class="pnl">+4.18 SOL</span></div>
    <div class="ctrl">Size SOL <input value="0.14" readonly></div>
    <div class="ctrl">Daily loss <input value="20%" readonly></div>
    <div class="spacer"></div>
    <div class="clock">29 Nov 18:04</div>
  </header>
  <div class="sample"><b>SAMPLE</b> Mockup figures only. Not live, and not a fit to real trades.</div>
  <main class="main">{body}</main>
</div>
</body></html>
"""


def score_cls(n: int) -> str:
    if n >= 85:
        return "hi"
    if n >= 70:
        return "mid"
    return "lo"


def avatars(names: list[str]) -> str:
    colors = ["#86efac", "#4ade80", "#bbf7d0", "#d9f99d", "#6ee7b7"]
    bits = []
    for i, name in enumerate(names):
        bits.append(f'<span class="av" style="background:{colors[i % len(colors)]}">{name[:1]}</span>')
    return f'<span class="avs" title="{", ".join(names)}">{"".join(bits)}</span>'


COINS = [
    ("ORBIT", "Orbit", 86, True, 54, 48200, ["North", "Kestrel", "Moth"], "2m ago", "#86efac", "#14532d"),
    ("KITE", "Kite", 74, True, 22, 18400, ["North"], "4m ago", "#4ade80", "#052e16"),
    ("MOTH", "Moth", 91, True, 81, 126000, ["Kestrel", "Plover"], "12s ago", "#bbf7d0", "#166534"),
    ("NERA", "Nera", 41, False, 9, 6200, [], "9m ago", "#a3e635", "#1a2e05"),
    ("PULSE", "Pulse", 88, True, 63, 73400, ["Moth", "North"], "14m ago", "#6ee7b7", "#064e3b"),
    ("VELLUM", "Vellum", 63, False, 17, 9100, ["Ibis"], "21m ago", "#d9f99d", "#365314"),
    ("DRIFT", "Drift", 79, True, 38, 25100, ["Plover"], "33m ago", "#86efac", "#022c22"),
    ("HALO", "Halo", 96, True, 100, 410000, ["Kestrel", "North", "Ibis"], "1h ago", "#4ade80", "#052e16"),
    ("AXON", "Axon", 85, True, 47, 39000, ["Ibis"], "1h ago", "#86efac", "#14532d"),
    ("BRINE", "Brine", 58, False, 12, 4800, [], "2h ago", "#bef264", "#1a2e05"),
    ("CEDAR", "Cedar", 77, True, 29, 15200, ["Plover"], "2h ago", "#4ade80", "#052e16"),
    ("JUNO", "Juno", 93, True, 88, 210000, ["North", "Moth"], "3h ago", "#bbf7d0", "#064e3b"),
]


def live_feed() -> str:
    cards = []
    for ticker, name, sc, passed, curve, mcap, traders, age, c1, c2 in COINS:
        gate = '<span class="badge ok">GATES PASS</span>' if passed else '<span class="badge bad">GATE FAIL</span>'
        who = avatars(traders) if traders else '<span class="faint">no tracked traders</span>'
        cards.append(f"""
        <article class="coin-card">
          <div class="coin-img" style="background:linear-gradient(145deg,{c2},{c1})">{ticker[:1]}</div>
          <div class="coin-body">
            <div class="row"><span class="ticker">{ticker}</span><span class="faint">{age}</span></div>
            <div class="row"><span class="muted">{name}</span><span class="mcap">${mcap/1000:.1f}K</span></div>
            <div class="curve" title="bonding curve"><span style="width:{curve}%"></span></div>
            <div class="curve-lab"><span>curve {curve}%</span><span>{'graduated' if curve==100 else f'{curve*85/100:.0f} / 85 SOL'}</span></div>
            <div class="row"><span class="score {score_cls(sc)}">{sc}</span>{gate}</div>
            <div class="row"><span class="faint">In it</span>{who}</div>
          </div>
        </article>""")
    body = f"""
    <div class="page-head"><h1>Live Feed</h1><p>New launches · score, gates, curve, tracked traders</p></div>
    <div class="filters">
      <span class="chip on">All</span><span class="chip">Gates passed</span><span class="chip">Score 85+</span>
      <span class="chip">Has traders</span>
      <input value="Filter ticker or mint" readonly style="margin-left:auto;width:220px">
    </div>
    <div class="coin-grid">{"".join(cards)}</div>
    """
    return shell("Live Feed", body, "Live Feed")


def candles_svg() -> str:
    rng = random.Random(3)
    price = 1.0
    bars = []
    for i in range(42):
        drift = 0.045 if i < 16 else (-0.02 if i < 28 else 0.012)
        o = price
        c = max(0.2, price * (1 + drift + rng.uniform(-0.035, 0.04)))
        h = max(o, c) * (1 + rng.uniform(0, 0.035))
        l = min(o, c) * (1 - rng.uniform(0, 0.03))
        price = c
        bars.append((o, h, l, c))
    lo, hi = min(b[2] for b in bars), max(b[1] for b in bars)
    W, H, pad = 760, 280, 16

    def y(p):
        return pad + (1 - (p - lo) / (hi - lo)) * (H - 2 * pad)

    parts = [f'<svg class="chart" viewBox="0 0 {W} {H}" preserveAspectRatio="none">']
    parts.append(f'<rect width="{W}" height="{H}" fill="#0e0e0e"/>')
    for i in range(4):
        yy = pad + i * (H - 2 * pad) / 3
        parts.append(f'<line x1="0" y1="{yy:.1f}" x2="{W}" y2="{yy:.1f}" stroke="#222" stroke-width="1"/>')
    slot = (W - 24) / len(bars)
    for i, (o, h, l, c) in enumerate(bars):
        x = 12 + i * slot + slot / 2
        up = c >= o
        col = "#86efac" if up else "#fb7185"
        parts.append(f'<line x1="{x:.1f}" y1="{y(h):.1f}" x2="{x:.1f}" y2="{y(l):.1f}" stroke="{col}" stroke-width="1.2"/>')
        top, bot = y(max(o, c)), y(min(o, c))
        parts.append(f'<rect x="{x-slot*0.28:.1f}" y="{top:.1f}" width="{slot*0.56:.1f}" height="{max(1.5, bot-top):.1f}" fill="{col}" rx="1"/>')
    # paper in at bar 8, out at bar 22
    for idx, label, col in ((8, "paper in", "#86efac"), (22, "paper out", "#fbbf24")):
        x = 12 + idx * slot + slot / 2
        yy = y(bars[idx][3])
        parts.append(f'<circle cx="{x:.1f}" cy="{yy:.1f}" r="4" fill="{col}" stroke="#050605" stroke-width="1"/>')
        parts.append(f'<text x="{x+6:.1f}" y="{yy-6:.1f}" fill="{col}" font-size="11">{label}</text>')
    parts.append("</svg>")
    return "".join(parts)


def coin_screen() -> str:
    rules = [("Whale", 0.86), ("Buy pressure", 0.74), ("Early", 0.91), ("Holders", 0.66),
             ("Narrative", 0.40), ("Momentum", 0.88), ("Liquidity", 0.71)]
    rule_html = "".join(
        f'<div class="rule"><span>{n}</span><div class="curve"><span style="width:{v*100:.0f}%"></span></div><span class="mono">{v:.2f}</span></div>'
        for n, v in rules
    )
    holders = [
        ("SMPL…dev1", "4.2%", True),
        ("SMPL…aa91", "3.1%", False),
        ("SMPL…k20", "2.4%", False),
        ("SMPL…q7", "1.8%", False),
        ("SMPL…m4", "1.5%", False),
    ]
    hold_html = "".join(
        f'<div class="holder"><span class="mono">{a}{("<span class=dev>DEV</span>" if dev else "")}</span><div class="hbar" style="width:70px"><span style="width:{pct}"></span></div><span class="mono">{pct}</span></div>'
        for a, pct, dev in holders
    )
    tape = [
        ("2m", "buy", "1.20", "North"),
        ("2m", "buy", "0.40", "—"),
        ("3m", "sell", "0.15", "—"),
        ("4m", "buy", "2.10", "Kestrel"),
        ("6m", "buy", "0.55", "Moth"),
        ("7m", "sell", "0.80", "—"),
    ]
    tape_html = "".join(
        f'<tr><td class="faint">{t}</td><td class="{"lime" if s=="buy" else "red"}">{s}</td><td class="mono">{sol}</td><td>{w}</td></tr>'
        for t, s, sol, w in tape
    )
    body = f"""
    <div class="coin-layout">
      <section class="panel" style="display:flex;flex-direction:column;min-height:0">
        <h2>Price <span class="sub">candles from snapshots · paper marks</span><span class="expand" title="Expand"></span></h2>
        <div class="chart-wrap">{candles_svg()}</div>
      </section>
      <section class="panel">
        <div class="pad">
          <div class="id-head">
            <div class="id-img" style="background:linear-gradient(145deg,#14532d,#86efac)">O</div>
            <div style="flex:1">
              <div class="row"><span class="ticker">ORBIT</span><span class="score hi">86</span></div>
              <div class="muted">Orbit · SMPLorbit111…9kQ <span class="copy">copy</span></div>
            </div>
          </div>
          <div class="kvs" style="margin-top:10px">
            <div><span>Market cap</span><b class="lime">$48.2K</b></div>
            <div><span>Price</span><b>0.000048 SOL</b></div>
            <div><span>Holders</span><b>186</b></div>
            <div><span>Age</span><b>6m</b></div>
          </div>
          <div class="curve" style="margin-top:8px"><span style="width:54%"></span></div>
          <div class="curve-lab"><span>Bonding curve</span><span>46 / 85 SOL</span></div>
          <div style="margin-top:8px"><span class="btn">Open external market</span></div>
          <p class="faint" style="margin:8px 0 0">No image or socials in collected metadata.</p>
        </div>
      </section>
      <section class="panel pad">
        <div class="row" style="margin-bottom:6px"><b>Score breakdown</b><span class="badge ok">ALL GATES PASS</span></div>
        <div class="gates" style="margin-bottom:6px">
          <span class="badge ok">liquidity</span><span class="badge ok">holders</span><span class="badge ok">authorities</span>
          <span class="badge ok">dev sold</span><span class="badge ok">cluster</span>
        </div>
        {rule_html}
      </section>
      <div class="span2" style="grid-column:2;grid-row:2">
        <section class="panel pad" style="flex:1">
          <div class="row"><b>Tracked in ORBIT</b>{avatars(["North","Kestrel","Moth"])}</div>
          <div class="mini" style="margin-top:6px">North bought 1.2 SOL at 2m · Kestrel 2.1 SOL at 4m · Moth still in</div>
          <div style="margin-top:8px"><b>Our paper</b> <span class="lime">in 2m · out marked on chart · +18% sample</span></div>
        </section>
      </div>
    </div>
    """
    # The layout above is messy because span2 and the third right cards conflict.
    # Rebuild coin body more carefully below — this return is replaced.
    return body


def coin_screen_page() -> str:
    rules = [("Whale", 0.86), ("Buy pressure", 0.74), ("Early", 0.91), ("Holders", 0.66),
             ("Narrative", 0.40), ("Momentum", 0.88), ("Liquidity", 0.71)]
    rule_html = "".join(
        f'<div class="rule"><span>{n}</span><div class="curve"><span style="width:{v*100:.0f}%"></span></div><span class="mono">{v:.2f}</span></div>'
        for n, v in rules
    )
    holders = [("SMPL…dev1", 4.2, True), ("SMPL…aa91", 3.1, False), ("SMPL…k20", 2.4, False), ("SMPL…q7", 1.8, False)]
    hold_html = []
    for addr, pct, dev in holders:
        flag = '<span class="dev">DEV</span>' if dev else ""
        hold_html.append(
            f'<div class="holder"><span class="mono">{addr}{flag}</span>'
            f'<div class="hbar" style="width:64px"><span style="width:{pct*8:.0f}%"></span></div>'
            f'<span class="mono">{pct:.1f}%</span></div>'
        )
    tape = [("2m", "buy", "1.20", "North"), ("3m", "sell", "0.15", "—"),
            ("4m", "buy", "2.10", "Kestrel"), ("6m", "buy", "0.55", "Moth")]
    rows = "".join(
        f'<tr><td class="faint">{t}</td><td class="{"lime" if s=="buy" else "red"}">{s}</td><td class="mono right">{sol}</td><td>{w}</td></tr>'
        for t, s, sol, w in tape
    )
    body = f"""
    <div class="coin-layout">
      <section class="panel" style="display:flex;flex-direction:column;min-height:0">
        <h2>ORBIT price <span class="sub">snapshot candles · paper in / out</span><i class="expand"></i></h2>
        <div class="chart-wrap">{candles_svg()}</div>
      </section>
      <section class="panel" style="overflow:auto">
        <div class="pad">
          <div class="id-head">
            <div class="id-img" style="background:linear-gradient(145deg,#14532d,#86efac)">O</div>
            <div style="flex:1">
              <div class="row"><span class="ticker">ORBIT</span><span class="score hi">86</span></div>
              <div class="muted" style="font-size:12px">Orbit</div>
            </div>
          </div>
          <div class="mono faint" style="margin-top:6px">SMPLorbit111…9kQ <span class="copy">copy</span></div>
          <div class="kvs" style="margin-top:8px">
            <div><span>Mcap</span><b class="lime">$48.2K</b></div>
            <div><span>Holders</span><b>186</b></div>
          </div>
          <div class="curve" style="margin-top:8px"><span style="width:54%"></span></div>
          <div class="curve-lab"><span>Curve 46 / 85 SOL</span><span>54%</span></div>
          <div style="margin-top:8px"><span class="btn">Open external market</span></div>
          <p class="faint" style="margin:6px 0 0">No image or socials stored.</p>
        </div>
        <div class="pad" style="padding-top:0">
          <b>Top holders</b>
          {"".join(hold_html)}
        </div>
      </section>
      <section class="panel pad">
        <div class="row"><b>Score 86</b><span class="badge ok">GATES PASS</span></div>
        <div class="gates" style="margin:6px 0">{'<span class="badge ok">liq</span><span class="badge ok">holders</span><span class="badge ok">mint</span><span class="badge ok">dev</span><span class="badge ok">cluster</span>'}</div>
        {rule_html}
      </section>
      <section class="panel" style="display:flex;flex-direction:column;min-height:0">
        <div class="pad" style="padding-bottom:4px">
          <div class="row"><b>Tracked here</b>{avatars(["North","Kestrel","Moth"])}</div>
          <div class="mini">North 1.2 SOL · Kestrel 2.1 · Moth still in</div>
          <div class="mini lime">Paper +18% · marks on the chart</div>
        </div>
        <table class="tape"><thead><tr><th>Age</th><th>Side</th><th class="right">SOL</th><th>Trader</th></tr></thead><tbody>{rows}</tbody></table>
      </section>
    </div>
    """
    return shell("Coin Screen", body, "Coin Screen")


TRADERS = [
    ("Northline", "SMPL…n4k2", "Large Whale", "whale", 0.61, 0.42, 0.28, 86, "2.4m", "11m", 14.2, "2m", True, True),
    ("Kestrel", "SMPL…k8aa", "Medium Ultra-Sniper", "sniper", 0.68, 0.55, 0.31, 140, "1.1m", "4m", 9.6, "4m", True, True),
    ("Moth", "SMPL…m21c", "Medium Ultra-Sniper", "sniper", 0.57, 0.22, 0.11, 64, "3.0m", "9m", 3.1, "12s", False, True),
    ("Plover", "SMPL…p90", "Other", "other", 0.49, 0.08, 0.02, 41, "6.5m", "18m", 0.4, "14m", False, True),
    ("Ibis", "SMPL…ib7", "Large Whale", "whale", 0.54, 0.19, 0.09, 52, "4.2m", "22m", 6.8, "33m", True, True),
    ("Quill", "SMPL…q1", "Other", "other", None, None, None, 0, None, None, None, "—", False, False),
]


def spark(seed: int) -> str:
    rng = random.Random(seed)
    vals = [rng.uniform(-0.4, 1.1) for _ in range(16)]
    lo, hi = min(vals), max(vals)
    pts = []
    for i, v in enumerate(vals):
        x = 4 + i * 5
        y = 16 - (v - lo) / (hi - lo) * 12
        pts.append(f"{x:.1f},{y:.1f}")
    last = vals[-1]
    col = "#86efac" if last >= 0 else "#fb7185"
    return f'<svg width="84" height="20" viewBox="0 0 84 20"><polyline fill="none" stroke="{col}" stroke-width="1.4" points="{" ".join(pts)}"/></svg>'


def traders_page() -> str:
    rows = []
    for i, (name, addr, cat, ck, win, av, med, n, delay, hold, pnl, last, pin, has) in enumerate(TRADERS):
        star = '<span class="star">★</span>' if pin else '<span class="star off">☆</span>'
        on = " on" if name == "Kestrel" else ""
        if not has:
            rows.append(f'''<div class="trow{on}"><div>{star}</div><div><b>{name}</b><div class="mini mono">{addr}</div></div><div class="faint">no data yet</div></div>''')
            continue
        pnl_c = "lime" if pnl >= 0 else "red"
        rows.append(f'''<div class="trow{on}">
          <div>{star}</div>
          <div><b>{name}</b> <span class="cat {ck}">{cat}</span><div class="mini mono">{addr} · {n} trades · {last}</div></div>
          <div style="text-align:right"><div class="{pnl_c} mono">{pnl:+.1f}</div>{spark(i+3)}</div>
        </div>''')
    # kestrel profile detail
    hist = [("ORBIT", "2m", "$18K", "11m", "$41K", "+62%"),
            ("KITE", "4m", "$9K", "9m", "$14K", "+21%"),
            ("MOTH", "1m", "$22K", "5m", "$19K", "-8%"),
            ("PULSE", "3m", "$31K", "8m", "$70K", "+44%"),
            ("DRIFT", "6m", "$12K", "—", "—", "open")]
    hrows = "".join(
        f'<tr><td>{c}</td><td class="mono">{en}</td><td class="mono">{em}</td><td class="mono">{xn}</td><td class="mono">{xm}</td><td class="{"lime" if r.startswith("+") else "red" if r.startswith("-") else "muted"}">{r}</td></tr>'
        for c, en, em, xn, xm, r in hist
    )
    body = f"""
    <div class="page-head"><h1>Tracked Traders</h1><p>6 monitored · 2 pinned · Quill has no trades yet</p></div>
    <div class="traders">
      <section class="panel" style="overflow:hidden">
        <div class="filters" style="padding:10px 10px 0">
          <input value="Search name" readonly style="width:140px">
          <select><option>All categories</option></select>
          <span class="chip">Pinned</span>
        </div>
        <div style="padding:0 10px 6px" class="faint">Sort · realized PnL</div>
        {"".join(rows)}
      </section>
      <section class="panel" style="display:flex;flex-direction:column;min-height:0">
        <div class="pad">
          <div class="row">
            <div class="who"><span class="av" style="background:#86efac;width:36px;height:36px;font-size:14px;margin:0">K</span>
              <div><b style="font-size:16px">Kestrel</b><div class="mini mono">SMPL…k8aa <span class="copy">copy</span> <span class="lime">solscan</span></div></div>
            </div>
            <div><span class="cat sniper">Medium Ultra-Sniper</span> <span class="star">★ pinned</span></div>
          </div>
        </div>
        <div class="stats">
          <div class="statbox"><span>Win rate</span><b class="lime">68%</b></div>
          <div class="statbox"><span>Avg ROI</span><b>0.55</b></div>
          <div class="statbox"><span>Median ROI</span><b>0.31</b></div>
          <div class="statbox"><span>Trades</span><b>140</b></div>
          <div class="statbox"><span>Entry delay</span><b>1.1m</b></div>
          <div class="statbox"><span>Avg hold</span><b>4m</b></div>
          <div class="statbox"><span>Realized</span><b class="lime">+9.6 SOL</b></div>
          <div class="statbox"><span>Last active</span><b>4m ago</b></div>
        </div>
        <div style="display:grid;grid-template-columns:1.3fr 0.7fr;gap:8px;padding:0 12px 8px">
          <div>
            <div class="faint" style="margin-bottom:4px">Trade history</div>
            <table><thead><tr><th>Coin</th><th>Entry</th><th>Entry mcap</th><th>Exit</th><th>Exit mcap</th><th>Return</th></tr></thead>
            <tbody>{hrows}</tbody></table>
          </div>
          <div>
            <div class="faint">Timing · this wallet</div>
            {mini_hist()}
            <div class="faint" style="margin-top:8px">Holds now</div>
            <div class="mini">DRIFT · entered 6m after launch</div>
            <div class="faint" style="margin-top:8px">Newest</div>
            <div class="mini lime">buy PULSE 0.8 SOL · 4m ago</div>
            <div class="mini red">sell KITE 0.4 SOL · 9m ago</div>
          </div>
        </div>
        <div style="flex:1;min-height:0;margin:0 12px 12px;display:flex;flex-direction:column;background:#0e0e0e;border-radius:12px">
          <div class="faint" style="padding:6px 8px 0">Entry vs exit multiple · this wallet · log scale</div>
          <div class="chart-wrap">{scatter(make_dots()[:70], "mult")}</div>
        </div>
      </section>
    </div>
    """
    return shell("Tracked Traders", body, "Tracked Traders")


def mini_hist() -> str:
    heights = [8, 18, 34, 28, 14, 9, 5]
    bars = []
    for i, h in enumerate(heights):
        x = 8 + i * 22
        bars.append(f'<rect x="{x}" y="{40-h}" width="14" height="{h}" rx="3" fill="#86efac"/>')
    return f'<svg viewBox="0 0 170 48" width="100%" height="48">{"".join(bars)}<text x="8" y="47" fill="#737373" font-size="8">entry delay →</text></svg>'


def make_dots():
    rng = random.Random(11)
    dots = []
    for _ in range(260):
        if rng.random() < 0.58:
            entry = rng.uniform(1.7, 4.1)
            mult = min(140, max(0.7, rng.lognormvariate(math.log(7.2), 0.32)))
            hold = min(36, max(0.6, rng.lognormvariate(math.log(8), 0.35)))
        else:
            entry = rng.uniform(0.2, 1.3) if rng.random() < 0.45 else rng.uniform(7, 32)
            mult = min(90, max(0.45, rng.lognormvariate(math.log(1.7), 0.42)))
            hold = min(40, max(0.4, rng.lognormvariate(math.log(5), 0.45)))
        sol = rng.choice([0.3, 0.5, 0.8, 1.2, 2.0, 3.5, 6.0])
        dots.append({"e": entry, "m": mult, "h": hold, "s": sol, "x": entry + hold})
    return dots


def median(xs):
    s = sorted(xs)
    n = len(s)
    if n == 0:
        return None
    if n % 2:
        return s[n // 2]
    return 0.5 * (s[n // 2 - 1] + s[n // 2])


def bootstrap(xs, seed=3):
    rng = random.Random(seed)
    n = len(xs)
    if n < 30:
        return None
    boots = []
    for _ in range(400):
        sample = [xs[rng.randrange(n)] for _ in range(n)]
        boots.append(median(sample))
    boots.sort()
    return median(xs), boots[10], boots[389]


def best_bin(dots, key, edges, value="m"):
    best = None
    for a, b in zip(edges, edges[1:]):
        chunk = [d[value] for d in dots if a <= d[key] < b]
        if len(chunk) < 30:
            continue
        med = median(chunk)
        if best is None or med > best[0]:
            ci = bootstrap(chunk, seed=int(a * 10 + 1))
            best = (med, a, b, len(chunk), ci)
    return best


def hold_color(h):
    # short hold lime, long hold amber
    t = max(0, min(1, h / 30))
    # interpolate #86efac -> #fbbf24
    r1, g1, b1 = 0x86, 0xEF, 0xAC
    r2, g2, b2 = 0xFB, 0xBF, 0x24
    r = int(r1 + (r2 - r1) * t)
    g = int(g1 + (g2 - g1) * t)
    b = int(b1 + (b2 - b1) * t)
    return f"#{r:02x}{g:02x}{b:02x}"


def scatter(dots, mode: str) -> str:
    W, H = 560, 300
    L, R, T, B = 46, 12, 12, 28
    iw, ih = W - L - R, H - T - B
    parts = [f'<svg class="chart" viewBox="0 0 {W} {H}">', f'<rect width="{W}" height="{H}" fill="#0e0e0e"/>']
    if mode == "mult":
        y0, y1 = math.log10(0.8), math.log10(160)

        def yp(m):
            t = (math.log10(max(m, 0.8)) - y0) / (y1 - y0)
            return T + (1 - t) * ih

        for tick in (1, 2, 5, 10, 20, 50, 100):
            yy = yp(tick)
            parts.append(f'<line x1="{L}" y1="{yy:.1f}" x2="{W-R}" y2="{yy:.1f}" stroke="#222"/>')
            parts.append(f'<text x="{L-6}" y="{yy+3:.1f}" fill="#737373" font-size="9" text-anchor="end">{tick}x</text>')
        parts.append(f'<text x="{L}" y="14" fill="#737373" font-size="9">log scale · 1x to 100x+</text>')
    else:
        def yp(m):
            return T + (1 - max(0, min(45, m)) / 45) * ih

        for tick in (0, 10, 20, 30, 40):
            yy = yp(tick)
            parts.append(f'<line x1="{L}" y1="{yy:.1f}" x2="{W-R}" y2="{yy:.1f}" stroke="#222"/>')
            parts.append(f'<text x="{L-6}" y="{yy+3:.1f}" fill="#737373" font-size="9" text-anchor="end">{tick}m</text>')
    def xp(e):
        return L + max(0, min(40, e)) / 40 * iw

    for tick in (0, 10, 20, 30, 40):
        xx = xp(tick)
        parts.append(f'<text x="{xx}" y="{H-8}" fill="#737373" font-size="9" text-anchor="middle">{tick}m</text>')
    # contour around the dense early cluster
    cx, cy = xp(3.0), yp(7.2 if mode == "mult" else 11)
    parts.append(f'<ellipse cx="{cx:.1f}" cy="{cy:.1f}" rx="70" ry="36" fill="rgba(134,239,172,0.08)" stroke="#86efac" stroke-opacity="0.45" stroke-dasharray="3 3"/>')
    for d in dots:
        yv = d["m"] if mode == "mult" else d["x"]
        r = 2.1 + d["s"] * 0.7
        parts.append(f'<circle cx="{xp(d["e"]):.1f}" cy="{yp(yv):.1f}" r="{r:.1f}" fill="{hold_color(d["h"])}" fill-opacity="0.85"/>')
    # binned median line
    edges = [0, 2, 4, 8, 14, 22, 40]
    pts = []
    for a, b in zip(edges, edges[1:]):
        chunk = [d for d in dots if a <= d["e"] < b]
        if len(chunk) < 8:
            continue
        mid = (a + b) / 2
        if mode == "mult":
            val = median([d["m"] for d in chunk])
        else:
            val = median([d["x"] for d in chunk])
        pts.append(f"{xp(mid):.1f},{yp(val):.1f}")
    if pts:
        parts.append(f'<polyline fill="none" stroke="#f5f5f5" stroke-width="1.6" points="{" ".join(pts)}"/>')
    parts.append("</svg>")
    return "".join(parts)


def hist_svg(dots) -> str:
    edges = [0, 1, 2, 4, 8, 15, 30, 45]
    counts = []
    for a, b in zip(edges, edges[1:]):
        counts.append(sum(1 for d in dots if a <= d["e"] < b))
    peak = max(counts) or 1
    W, H = 360, 120
    parts = [f'<svg class="chart" viewBox="0 0 {W} {H}">']
    slot = (W - 20) / len(counts)
    for i, c in enumerate(counts):
        h = 8 + c / peak * 78
        x = 8 + i * slot
        parts.append(f'<rect x="{x:.1f}" y="{H-22-h:.1f}" width="{slot-6:.1f}" height="{h:.1f}" rx="4" fill="#86efac"/>')
        parts.append(f'<text x="{x+slot/2-3:.1f}" y="{H-8}" fill="#737373" font-size="9">{edges[i]:.0f}</text>')
    parts.append("</svg>")
    return "".join(parts)


def heat_svg(dots) -> str:
    ee = [0, 2, 4, 8, 16, 40]
    hh = [0, 3, 8, 15, 40]
    W, H = 360, 120
    parts = [f'<svg class="chart" viewBox="0 0 {W} {H}">']
    cw, ch = 64, 22
    for i, (a, b) in enumerate(zip(ee, ee[1:])):
        for j, (c, d) in enumerate(zip(hh, hh[1:])):
            chunk = [x["m"] for x in dots if a <= x["e"] < b and c <= x["h"] < d]
            n = len(chunk)
            x, y = 36 + i * cw, 8 + j * ch
            if n < 30:
                fill, label = "#1c1c1c", f"n={n}"
                col = "#737373"
            else:
                med = median(chunk)
                # green if med>3 else red-ish
                fill = "#14532d" if med >= 3 else "#3f1d24"
                label = f"{med:.1f}x"
                col = "#86efac" if med >= 3 else "#fb7185"
            parts.append(f'<rect x="{x}" y="{y}" width="{cw-4}" height="{ch-3}" rx="4" fill="{fill}"/>')
            parts.append(f'<text x="{x+6}" y="{y+13}" fill="{col}" font-size="9">{label}</text>')
    parts.append("</svg>")
    return "".join(parts)


def timing_page(dots) -> str:
    entry = best_bin(dots, "e", [0, 1, 2, 4, 8, 16, 40])
    exit_t = best_bin(dots, "x", [0, 4, 8, 14, 22, 45])
    # entry best
    emed, ea, eb, en, eci = entry
    xmed, xa, xb, xn, xci = exit_t
    # multiple band inside best entry window
    in_win = [d["m"] for d in dots if ea <= d["e"] < eb]
    p25 = sorted(in_win)[len(in_win) // 4]
    p75 = sorted(in_win)[(3 * len(in_win)) // 4]
    n = len(dots)
    body = f"""
    <div class="timing">
    <div class="page-head"><h1>Timing Lab</h1><p>Profitable tracked traders · each graph is its own card</p></div>
    <div class="filters">
      <span class="chip on">Profitable only</span>
      <label class="muted">Trades / month <input value="30" readonly style="width:48px"></label>
      <label class="muted">Min win <input value="45%" readonly style="width:56px"></label>
      <label class="muted">From <input value="2026-10-01" readonly style="width:110px"></label>
      <label class="muted">To <input value="2026-11-29" readonly style="width:110px"></label>
      <span class="lime" style="margin-left:auto">12 traders · {n} trades</span>
    </div>
    <div class="summary">
      <div class="sum"><div class="lbl">Best entry window</div><div class="val">{ea:.0f}–{eb:.0f} min after launch</div>
        <div class="meta">median exit {emed:.1f}x · 95% CI {eci[1]:.1f}x–{eci[2]:.1f}x · n={en}</div></div>
      <div class="sum"><div class="lbl">Best exit multiple</div><div class="val">{p25:.1f}x–{p75:.1f}x</div>
        <div class="meta">middle half inside that entry window · n={len(in_win)} · log scale, uncapped</div></div>
      <div class="sum"><div class="lbl">Best exit time</div><div class="val">{xa:.0f}–{xb:.0f} min</div>
        <div class="meta">median {xmed:.1f}x · 95% CI {xci[1]:.1f}x–{xci[2]:.1f}x · n={xn}</div></div>
      <div class="sum"><div class="lbl">Included</div><div class="val">{n}</div>
        <div class="meta">Above the 30-trade floor. Below it the card says not enough data.</div></div>
    </div>
    <div class="grid-charts">
      <section class="panel" style="display:flex;flex-direction:column">
        <h2>Entry time vs exit multiple <span class="sub">y log 1x–100x+</span><i class="expand"></i></h2>
        <div class="legend"><span><i class="sw" style="background:#86efac"></i>short hold</span><span><i class="sw" style="background:#fbbf24"></i>long hold</span><span>size = SOL</span><span>line = binned median</span></div>
        <div class="chart-wrap">{scatter(dots, "mult")}</div>
      </section>
      <section class="panel" style="display:flex;flex-direction:column">
        <h2>Entry time vs exit time <span class="sub">minutes after launch</span><i class="expand"></i></h2>
        <div class="legend"><span>same dots</span><span>contour = dense pocket</span><span>one card, not combined</span></div>
        <div class="chart-wrap">{scatter(dots, "time")}</div>
      </section>
    </div>
    <div class="grid-bot">
      <section class="panel"><h2>Entry delay <span class="sub">n={n}</span></h2>{hist_svg(dots)}</section>
      <section class="panel"><h2>Entry × hold <span class="sub">color only if n≥30</span></h2>{heat_svg(dots)}</section>
      <section class="panel"><div class="empty"><b>Not enough data</b>Hour-of-day slice · n=11 · need 30. No estimate shown.</div></section>
    </div>
    </div>
    """
    return shell("Timing Lab", body, "Timing Lab")


def paper_page() -> str:
    opens = [
        ("ORBIT", "2m ago", "0.14", "+18%", "86", "open"),
        ("KITE", "11m ago", "0.14", "-6%", "74", "open"),
        ("PULSE", "20m ago", "0.14", "+9%", "88", "open"),
    ]
    closed = [
        ("MOTH", "+0.082", "+41%", "8m", "take-profit", "91"),
        ("HALO", "+0.210", "+96%", "22m", "trailing", "96"),
        ("NERA", "-0.044", "-22%", "6m", "stop", "41"),
        ("DRIFT", "+0.031", "+12%", "15m", "time", "79"),
        ("VELLUM", "-0.061", "-31%", "4m", "rug", "63"),
        ("AXON", "+0.054", "+27%", "18m", "take-profit", "85"),
    ]
    orows = "".join(
        f'<tr><td><b>{c}</b></td><td class="faint">{age}</td><td class="mono">{sz}</td><td class="{"lime" if u.startswith("+") else "red"}">{u}</td><td><span class="score {score_cls(int(sc))}">{sc}</span></td><td class="muted">{st}</td></tr>'
        for c, age, sz, u, sc, st in opens
    )
    crows = "".join(
        f'<tr><td><b>{c}</b></td><td class="mono {"lime" if p.startswith("+") else "red"}">{p}</td><td class="{"lime" if pct.startswith("+") else "red"}">{pct}</td><td class="mono">{hold}</td><td class="muted">{why}</td><td><span class="score {score_cls(int(sc))}">{sc}</span></td></tr>'
        for c, p, pct, hold, why, sc in closed
    )
    body = f"""
    <div class="page-head"><h1>Paper trades &amp; P&amp;L</h1><p>This engine run · fees included · sample book</p></div>
    <div class="cards">
      <div class="card"><div class="lbl">Today</div><div class="val lime">+4.18</div><div class="hint">SOL · 6 closed today</div></div>
      <div class="card"><div class="lbl">Open</div><div class="val">3</div><div class="hint">size 0.14 SOL each</div></div>
      <div class="card"><div class="lbl">Win rate</div><div class="val lime">67%</div><div class="hint">4 of 6 closed</div></div>
      <div class="card"><div class="lbl">Net after fees</div><div class="val lime">+0.272</div><div class="hint">SOL on this run</div></div>
    </div>
    <div style="display:grid;grid-template-columns:1fr 1.2fr;gap:10px;align-items:start">
      <section class="panel">
        <h2>Open <span class="sub">live marks</span></h2>
        <table><thead><tr><th>Coin</th><th>Age</th><th>Size</th><th>Unreal</th><th>Score</th><th></th></tr></thead><tbody>{orows}</tbody></table>
      </section>
      <section class="panel">
        <h2>Closed <span class="sub">realized SOL</span></h2>
        <table><thead><tr><th>Coin</th><th>PnL SOL</th><th>Return</th><th>Hold</th><th>Exit</th><th>Score</th></tr></thead><tbody>{crows}</tbody></table>
      </section>
    </div>
    """
    return shell("Paper P&L", body, "Paper P&L")


def main():
    dots = make_dots()
    pages = {
        "live-feed.html": live_feed(),
        "coin-screen.html": coin_screen_page(),
        "tracked-traders.html": traders_page(),
        "timing-lab.html": timing_page(dots),
        "paper.html": paper_page(),
    }
    for name, html in pages.items():
        (OUT / name).write_text(html, encoding="utf-8")
        print(name, len(html))
    # sanity: summary bins
    print("dots", len(dots))
    print("entry", best_bin(dots, "e", [0, 1, 2, 4, 8, 16, 40]))
    print("exit", best_bin(dots, "x", [0, 4, 8, 14, 22, 45]))


if __name__ == "__main__":
    main()

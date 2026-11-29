/* Small offline helpers: relative time, copy, and SVG charts from JSON. */
(function () {
  function rel(ms) {
    if (ms == null || ms === "") return "";
    var s = Math.max(0, (Date.now() - Number(ms)) / 1000);
    if (s < 60) return Math.floor(s) + "s ago";
    if (s < 3600) return Math.floor(s / 60) + "m ago";
    if (s < 86400) return Math.floor(s / 3600) + "h ago";
    return Math.floor(s / 86400) + "d ago";
  }
  function tick() {
    document.querySelectorAll("[data-ms]").forEach(function (el) {
      el.textContent = rel(el.getAttribute("data-ms"));
    });
  }
  tick();
  setInterval(tick, 15000);

  document.querySelectorAll("[data-copy]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var v = btn.getAttribute("data-copy");
      if (navigator.clipboard) navigator.clipboard.writeText(v);
      btn.textContent = "copied";
    });
  });

  var menu = document.getElementById("menu");
  var side = document.querySelector(".side");
  if (menu && side) menu.addEventListener("click", function () { side.classList.toggle("open"); });

  function json(id) {
    var el = document.getElementById(id);
    if (!el) return null;
    try { return JSON.parse(el.textContent); } catch (e) { return null; }
  }

  function holdColor(h) {
    var t = Math.max(0, Math.min(1, (h || 0) / 30));
    var r = Math.round(0x86 + (0xfb - 0x86) * t);
    var g = Math.round(0xef + (0xbf - 0xef) * t);
    var b = Math.round(0xac + (0x24 - 0xac) * t);
    return "rgb(" + r + "," + g + "," + b + ")";
  }

  function scatter(svgId, data, mode) {
    var svg = document.getElementById(svgId);
    if (!svg || !data) return;
    var pts = (data.points || []).concat(data.paper || []);
    var W = 640, H = 300, L = 48, R = 12, T = 16, B = 28;
    var iw = W - L - R, ih = H - T - B;
    function xOf(v) { return L + Math.max(0, Math.min(40, v)) / 40 * iw; }
    var yOf;
    var ticks;
    if (mode === "log") {
      var y0 = Math.log10(0.8), y1 = Math.log10(160);
      yOf = function (m) {
        var t = (Math.log10(Math.max(m, 0.8)) - y0) / (y1 - y0);
        return T + (1 - t) * ih;
      };
      ticks = [1, 2, 5, 10, 20, 50, 100];
    } else {
      yOf = function (m) { return T + (1 - Math.max(0, Math.min(45, m)) / 45) * ih; };
      ticks = [0, 10, 20, 30, 40];
    }
    var parts = ['<rect width="' + W + '" height="' + H + '" fill="#0e0e0e"/>'];
    ticks.forEach(function (tk) {
      var yy = yOf(mode === "log" ? tk : tk);
      parts.push('<line x1="' + L + '" y1="' + yy + '" x2="' + (W - R) + '" y2="' + yy + '" stroke="#222"/>');
      parts.push('<text x="' + (L - 6) + '" y="' + (yy + 3) + '" fill="#737373" font-size="10" text-anchor="end">' + tk + (mode === "log" ? "x" : "m") + "</text>");
    });
    [0, 10, 20, 30, 40].forEach(function (tk) {
      var xx = xOf(tk);
      parts.push('<text x="' + xx + '" y="' + (H - 8) + '" fill="#737373" font-size="10" text-anchor="middle">' + tk + "m</text>");
    });
    (data.median_line || []).forEach(function (p, i, arr) {
      if (i === 0) return;
      var a = arr[i - 1];
      parts.push('<line x1="' + xOf(a.x) + '" y1="' + yOf(a.y) + '" x2="' + xOf(p.x) + '" y2="' + yOf(p.y) + '" stroke="#f5f5f5" stroke-width="1.4"/>');
    });
    pts.forEach(function (p) {
      if (p.y == null || !isFinite(p.y)) return;
      var r = 2.2 + (p.size_sol || 0) * 0.6;
      var fill = p.series === "paper" ? "#fbbf24" : holdColor(p.hold_min);
      parts.push('<circle cx="' + xOf(p.x) + '" cy="' + yOf(p.y) + '" r="' + r + '" fill="' + fill + '" fill-opacity="0.85"/>');
    });
    svg.setAttribute("viewBox", "0 0 " + W + " " + H);
    svg.innerHTML = parts.join("");
  }

  var timing = json("timing-data");
  if (timing) {
    scatter("scatter-multiple", timing.scatter_multiple, "log");
    if (timing.scatter_since_10k) scatter("scatter-since", timing.scatter_since_10k, "log");
    var time = timing.scatter_time || {};
    time.median_line = [];
    scatter("scatter-time", time, "linear");
    drawHist("entry-hist", timing.entry_hist);
    drawHeat("heat", timing.heatmap);
    drawBars("hour-bars", timing.hour_of_day);
  }
  var candles = json("candle-data");
  if (candles) drawCandles("price-chart", candles);

  function drawHist(id, hist) {
    var svg = document.getElementById(id);
    if (!svg || !hist || !hist.counts) return;
    var W = 360, H = 140, peak = Math.max.apply(null, hist.counts.concat([1]));
    var slot = (W - 16) / hist.counts.length;
    var parts = ['<rect width="' + W + '" height="' + H + '" fill="#0e0e0e"/>'];
    hist.counts.forEach(function (c, i) {
      var h = 8 + c / peak * 90;
      var x = 8 + i * slot;
      parts.push('<rect x="' + x + '" y="' + (H - 24 - h) + '" width="' + (slot - 6) + '" height="' + h + '" rx="4" fill="#86efac"/>');
      parts.push('<text x="' + (x + 2) + '" y="' + (H - 8) + '" fill="#737373" font-size="9">' + hist.edges[i] + "</text>");
    });
    svg.setAttribute("viewBox", "0 0 " + W + " " + H);
    svg.innerHTML = parts.join("");
  }

  function drawHeat(id, heat) {
    var svg = document.getElementById(id);
    if (!svg || !heat || !heat.cells) return;
    var cols = (heat.entry_edges || []).length - 1;
    var rows = (heat.hold_edges || []).length - 1;
    var cw = 70, ch = 28, W = 40 + cols * cw, H = 20 + rows * ch;
    var parts = ['<rect width="' + W + '" height="' + H + '" fill="#0e0e0e"/>'];
    heat.cells.forEach(function (cell) {
      var x = 8 + cell.i * cw, y = 8 + cell.j * ch;
      var fill = "#1c1c1c", label = "n=" + cell.n, col = "#737373";
      if (cell.median != null) {
        fill = cell.median >= 3 ? "#14532d" : "#3f1d24";
        label = cell.median.toFixed(1) + "x";
        col = cell.median >= 3 ? "#86efac" : "#fb7185";
      }
      parts.push('<rect x="' + x + '" y="' + y + '" width="' + (cw - 4) + '" height="' + (ch - 4) + '" rx="4" fill="' + fill + '"/>');
      parts.push('<text x="' + (x + 6) + '" y="' + (y + 16) + '" fill="' + col + '" font-size="10">' + label + "</text>");
    });
    svg.setAttribute("viewBox", "0 0 " + W + " " + H);
    svg.innerHTML = parts.join("");
  }

  function drawBars(id, spec) {
    var svg = document.getElementById(id);
    if (!svg || !spec || !spec.counts || spec.insufficient) return;
    var W = 360, H = 120, peak = Math.max.apply(null, spec.counts.concat([1]));
    var slot = (W - 8) / spec.counts.length;
    var parts = ['<rect width="' + W + '" height="' + H + '" fill="#0e0e0e"/>'];
    spec.counts.forEach(function (c, i) {
      var h = c / peak * 80;
      var x = 4 + i * slot;
      parts.push('<rect x="' + x + '" y="' + (H - 16 - h) + '" width="' + Math.max(1, slot - 2) + '" height="' + h + '" fill="#86efac"/>');
    });
    svg.setAttribute("viewBox", "0 0 " + W + " " + H);
    svg.innerHTML = parts.join("");
  }

  function drawCandles(id, bars) {
    var svg = document.getElementById(id);
    if (!svg || !bars || !bars.length) return;
    var W = 760, H = 280, pad = 16;
    var lo = Math.min.apply(null, bars.map(function (b) { return b.l; }));
    var hi = Math.max.apply(null, bars.map(function (b) { return b.h; }));
    if (hi === lo) hi = lo + 1;
    function y(p) { return pad + (1 - (p - lo) / (hi - lo)) * (H - 2 * pad); }
    var slot = (W - 24) / bars.length;
    var parts = ['<rect width="' + W + '" height="' + H + '" fill="#0e0e0e"/>'];
    bars.forEach(function (b, i) {
      var x = 12 + i * slot + slot / 2;
      var up = b.c >= b.o;
      var col = up ? "#86efac" : "#fb7185";
      parts.push('<line x1="' + x + '" y1="' + y(b.h) + '" x2="' + x + '" y2="' + y(b.l) + '" stroke="' + col + '"/>');
      var top = y(Math.max(b.o, b.c)), bot = y(Math.min(b.o, b.c));
      parts.push('<rect x="' + (x - slot * 0.28) + '" y="' + top + '" width="' + (slot * 0.56) + '" height="' + Math.max(1.5, bot - top) + '" fill="' + col + '" rx="1"/>');
    });
    (bars.marks || []).forEach(function (m) {
      /* marks are timestamps matched loosely by index label already in the title */
    });
    svg.setAttribute("viewBox", "0 0 " + W + " " + H);
    svg.innerHTML = parts.join("");
  }

  var feed = document.getElementById("feed-root");
  if (feed) {
    setInterval(function () {
      fetch("/api/feed").then(function (r) { return r.json(); }).then(function (cards) {
        if (!Array.isArray(cards)) return;
        feed.innerHTML = cards.length ? cards.map(cardHtml).join("") : feed.getAttribute("data-empty");
      }).catch(function () {});
    }, 8000);
  }
  function cardHtml(c) {
    var score = c.score == null ? "" : '<span class="score ' + (c.score_band || "lo") + '">' + Number(c.score).toFixed(0) + "</span>";
    var gate = c.gates_passed == null ? "" : (c.gates_passed ? '<span class="badge ok">GATES PASS</span>' : '<span class="badge bad">GATE FAIL</span>');
    var curve = c.curve ? '<div class="curve"><span style="width:' + c.curve.pct + '%"></span></div><div class="curve-lab"><span>curve ' + Math.round(c.curve.pct) + '%</span><span>' + (c.curve.graduated ? "graduated" : (c.curve.sol.toFixed(0) + " / 85 SOL")) + "</span></div>" : '<div class="faint">no curve yet</div>';
    var who = (c.traders || []).length ? c.traders.map(function (n) { return '<span class="av">' + n.slice(0, 1) + "</span>"; }).join("") : '<span class="faint">no tracked traders</span>';
    var mcap = c.mcap == null ? "—" : "$" + Number(c.mcap).toLocaleString(undefined, { maximumFractionDigits: 0 });
    return '<a class="coin-card" href="/coin/' + c.mint + '"><div class="coin-img" style="background:linear-gradient(145deg,#14532d,#86efac)">' + (c.ticker || "?").slice(0, 1) + '</div><div class="coin-body"><div class="row"><span class="ticker">' + (c.ticker || "") + '</span><span class="faint" data-ms="' + (c.launch_utc_ms || "") + '"></span></div><div class="row"><span class="muted">' + (c.name || "") + '</span><span class="mcap">' + mcap + "</span></div>" + curve + '<div class="row">' + score + gate + '</div><div class="row"><span class="faint">In it</span><span class="avs">' + who + "</span></div></div></a>";
  }
})();

/* Polymarket Bot Dashboard — vanilla JS */
"use strict";

const $ = id => document.getElementById(id);
let activeProfile = null;

// ── Analytics charts ──────────────────────────────────────────────────────────
let equityChart = null;
let dailyChart = null;
let assetChart = null;
let entrypathChart = null;
let rollingWrChart = null;
let exitDonutChart = null;
let analyticsData = null;  // full dataset cached from /api/analytics
let activeRange = "all";
let equityCurvePoints = [];  // current filtered curve, for tooltip access
let activeWrWindow = 50;    // rolling WR window size

const CHART_GRID   = "rgba(48,54,61,0.8)";
const CHART_TICK   = { color: "#8b949e", font: { size: 9 } };
const GREEN        = "#3fb950";
const RED          = "#f85149";
const GREEN_BG     = "rgba(63,185,80,0.55)";
const RED_BG       = "rgba(248,81,73,0.55)";

function fmtDateLabel(ts) {
  const d = new Date(ts * 1000);
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric" })
    + " " + d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
}

function initAnalyticsCharts() {
  // ── Equity curve (large) ──────────────────────────────────────────────────
  equityChart = new Chart($("equity-chart").getContext("2d"), {
    type: "line",
    data: { labels: [], datasets: [{
      label: "Cumulative PnL",
      data: [],
      borderColor: "#58a6ff",
      backgroundColor: "rgba(88,166,255,0.07)",
      borderWidth: 1.5,
      pointRadius: 3,
      pointHoverRadius: 5,
      pointBackgroundColor: [],
      pointBorderWidth: 0,
      tension: 0.2,
      fill: true,
    }]},
    options: {
      responsive: true, maintainAspectRatio: false, animation: false,
      interaction: { mode: "index", intersect: false },
      plugins: {
        legend: { display: false },
        tooltip: {
          backgroundColor: "rgba(22,27,34,0.96)",
          borderColor: "#30363d", borderWidth: 1,
          titleColor: "#8b949e", bodyColor: "#c9d1d9",
          callbacks: {
            title: items => {
              const p = equityCurvePoints[items[0].dataIndex];
              return p ? fmtDateLabel(p.timestamp) : "";
            },
            label: item => {
              const p = equityCurvePoints[item.dataIndex];
              if (!p) return "";
              const q = p.question.length > 48 ? p.question.slice(0, 48) + "…" : p.question;
              return [
                q,
                `Trade: ${p.pnl >= 0 ? "+" : ""}${p.pnl.toFixed(4)} USDC`,
                `Running total: ${p.cumulative_pnl >= 0 ? "+" : ""}${p.cumulative_pnl.toFixed(2)} USDC`,
                `${p.asset} · ${p.timeframe} · ${p.side}`,
              ];
            },
          },
        },
      },
      scales: {
        x: {
          display: true,
          ticks: { ...CHART_TICK, maxTicksLimit: 6, maxRotation: 0 },
          grid: { display: false },
        },
        y: {
          grid: { color: CHART_GRID },
          ticks: { ...CHART_TICK, maxTicksLimit: 6,
            callback: v => (v >= 0 ? "+" : "") + v.toFixed(0),
          },
        },
      },
    },
  });

  // ── Daily P&L bar chart ───────────────────────────────────────────────────
  dailyChart = new Chart($("daily-chart").getContext("2d"), {
    type: "bar",
    data: { labels: [], datasets: [{
      label: "Net PnL",
      data: [],
      backgroundColor: [],
      borderWidth: 0,
      borderRadius: 2,
    }]},
    options: {
      responsive: true, maintainAspectRatio: false, animation: false,
      plugins: {
        legend: { display: false },
        tooltip: {
          backgroundColor: "rgba(22,27,34,0.96)",
          borderColor: "#30363d", borderWidth: 1,
          titleColor: "#8b949e", bodyColor: "#c9d1d9",
          callbacks: {
            label: item => {
              const d = item.chart.data._raw[item.dataIndex];
              return d
                ? [`PnL: ${d.pnl >= 0 ? "+" : ""}${d.pnl.toFixed(2)} USDC`, `W ${d.wins}  L ${d.losses}`]
                : "";
            },
          },
        },
      },
      scales: {
        x: { ticks: { ...CHART_TICK, maxRotation: 30 }, grid: { display: false } },
        y: { grid: { color: CHART_GRID }, ticks: CHART_TICK },
      },
    },
  });

  // ── By Asset bar chart ────────────────────────────────────────────────────
  assetChart = new Chart($("asset-chart").getContext("2d"), {
    type: "bar",
    data: { labels: [], datasets: [{
      label: "Net PnL",
      data: [],
      backgroundColor: [],
      borderWidth: 0,
      borderRadius: 2,
    }]},
    options: {
      responsive: true, maintainAspectRatio: false, animation: false,
      indexAxis: "y",
      plugins: {
        legend: { display: false },
        tooltip: {
          backgroundColor: "rgba(22,27,34,0.96)",
          borderColor: "#30363d", borderWidth: 1,
          titleColor: "#8b949e", bodyColor: "#c9d1d9",
          callbacks: {
            label: item => {
              const d = item.chart.data._raw[item.dataIndex];
              if (!d) return "";
              const wr = d.trades ? ((d.wins / d.trades) * 100).toFixed(0) + "%" : "—";
              return [`PnL: ${d.pnl >= 0 ? "+" : ""}${d.pnl.toFixed(2)} USDC`, `${d.trades} trades · win rate ${wr}`];
            },
          },
        },
      },
      scales: {
        x: { grid: { color: CHART_GRID }, ticks: CHART_TICK },
        y: { ticks: { ...CHART_TICK, font: { size: 10 } }, grid: { display: false } },
      },
    },
  });

  // ── By Entry Path bar chart ───────────────────────────────────────────────
  entrypathChart = new Chart($("entrypath-chart").getContext("2d"), {
    type: "bar",
    data: { labels: [], datasets: [{
      label: "Net PnL",
      data: [],
      backgroundColor: [],
      borderWidth: 0,
      borderRadius: 2,
    }]},
    options: {
      responsive: true, maintainAspectRatio: false, animation: false,
      indexAxis: "y",
      plugins: {
        legend: { display: false },
        tooltip: {
          backgroundColor: "rgba(22,27,34,0.96)",
          borderColor: "#30363d", borderWidth: 1,
          titleColor: "#8b949e", bodyColor: "#c9d1d9",
          callbacks: {
            label: item => {
              const d = item.chart.data._raw[item.dataIndex];
              if (!d) return "";
              const wr = d.trades ? ((d.wins / d.trades) * 100).toFixed(0) + "%" : "—";
              return [`PnL: ${d.pnl >= 0 ? "+" : ""}${d.pnl.toFixed(2)} USDC`, `${d.trades} trades · win rate ${wr}`];
            },
          },
        },
      },
      scales: {
        x: { grid: { color: CHART_GRID }, ticks: CHART_TICK },
        y: { ticks: { ...CHART_TICK, font: { size: 10 } }, grid: { display: false } },
      },
    },
  });

  // ── Rolling Win Rate chart ────────────────────────────────────────────────
  rollingWrChart = new Chart($("rolling-wr-chart").getContext("2d"), {
    type: "line",
    data: { labels: [], datasets: [
      {
        label: "Rolling WR",
        data: [],
        borderColor: "#58a6ff",
        backgroundColor: "rgba(88,166,255,0.08)",
        borderWidth: 1.5,
        pointRadius: 0,
        tension: 0.3,
        fill: true,
      },
      {
        label: "Baseline",
        data: [],
        borderColor: "rgba(210,153,34,0.6)",
        borderWidth: 1,
        borderDash: [4, 4],
        pointRadius: 0,
        fill: false,
      },
    ]},
    options: {
      responsive: true, maintainAspectRatio: false, animation: false,
      plugins: {
        legend: { display: false },
        tooltip: {
          backgroundColor: "rgba(22,27,34,0.96)",
          borderColor: "#30363d", borderWidth: 1,
          titleColor: "#8b949e", bodyColor: "#c9d1d9",
          callbacks: {
            title: items => `Trade #${items[0].label}`,
            label: item => item.datasetIndex === 0
              ? `Rolling WR: ${(item.raw * 100).toFixed(1)}%`
              : `Baseline: ${(item.raw * 100).toFixed(1)}%`,
          },
        },
      },
      scales: {
        x: { ticks: { ...CHART_TICK, maxTicksLimit: 6 }, grid: { display: false } },
        y: {
          min: 0, max: 1,
          grid: { color: CHART_GRID },
          ticks: { ...CHART_TICK, maxTicksLimit: 5, callback: v => (v * 100).toFixed(0) + "%" },
        },
      },
    },
  });

  // ── Exit reason donut ─────────────────────────────────────────────────────
  exitDonutChart = new Chart($("exit-donut-chart").getContext("2d"), {
    type: "doughnut",
    data: {
      labels: ["Resolved", "Trail Stop", "Stop Loss", "Sig. Reversed", "Other"],
      datasets: [{
        data: [0, 0, 0, 0, 0],
        backgroundColor: ["#3fb950", "#58a6ff", "#f85149", "#d2993e", "#8b949e"],
        borderColor: "#161b22",
        borderWidth: 2,
        hoverOffset: 4,
      }],
    },
    options: {
      responsive: true, maintainAspectRatio: false, animation: false,
      cutout: "65%",
      plugins: {
        legend: { display: false },
        tooltip: {
          backgroundColor: "rgba(22,27,34,0.96)",
          borderColor: "#30363d", borderWidth: 1,
          titleColor: "#8b949e", bodyColor: "#c9d1d9",
          callbacks: {
            label: item => {
              const total = item.dataset.data.reduce((a, b) => a + b, 0);
              const pct = total > 0 ? ((item.raw / total) * 100).toFixed(1) : "0.0";
              return `${item.label}: ${item.raw} (${pct}%)`;
            },
          },
        },
      },
    },
  });

  // ── Rolling WR window tab handlers ───────────────────────────────────────
  document.querySelectorAll(".rwr-tab").forEach(btn => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".rwr-tab").forEach(b => b.classList.remove("active"));
      btn.classList.add("active");
      activeWrWindow = parseInt(btn.dataset.window);
      if (analyticsData) updateRollingWR(analyticsData.equity_curve);
    });
  });

  // ── Time range tab handlers ───────────────────────────────────────────────
  document.querySelectorAll(".time-tab").forEach(btn => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".time-tab").forEach(b => b.classList.remove("active"));
      btn.classList.add("active");
      activeRange = btn.dataset.range;
      if (analyticsData) applyAnalyticsRange(analyticsData, activeRange);
    });
  });
}

function _rangeCutoff(range) {
  if (range === "today") {
    const d = new Date(); d.setHours(0, 0, 0, 0);
    return Math.floor(d.getTime() / 1000);
  }
  if (range === "7d") return Math.floor(Date.now() / 1000) - 7 * 86400;
  return 0;
}

function applyAnalyticsRange(data, range) {
  const cutoff = _rangeCutoff(range);
  const curve = range === "all"
    ? data.equity_curve
    : data.equity_curve.filter(p => p.timestamp >= cutoff);

  // Recompute running cumulative from 0 for filtered range
  let cum = 0;
  equityCurvePoints = curve.map(p => {
    cum = Math.round((cum + p.pnl) * 10000) / 10000;
    return { ...p, cumulative_pnl: cum };
  });

  // Filter breakdowns too
  const daily = range === "all"
    ? data.daily_bars
    : data.daily_bars.filter(d => d.date >= new Date(cutoff * 1000).toISOString().slice(0, 10));

  // Recompute by_asset and by_entry_path from filtered curve
  const assetMap = {};
  const pathMap = {};
  equityCurvePoints.forEach(p => {
    const a = p.asset || "BTC";
    const ep = p.entry_path || "UNKNOWN";
    if (!assetMap[a])  assetMap[a]  = { asset: a, wins: 0, losses: 0, pnl: 0, trades: 0 };
    if (!pathMap[ep])  pathMap[ep]  = { entry_path: ep, wins: 0, losses: 0, pnl: 0, trades: 0 };
    assetMap[a].trades++;   pathMap[ep].trades++;
    assetMap[a].pnl  = Math.round((assetMap[a].pnl  + p.pnl) * 10000) / 10000;
    pathMap[ep].pnl  = Math.round((pathMap[ep].pnl  + p.pnl) * 10000) / 10000;
    if (p.pnl > 0) { assetMap[a].wins++;  pathMap[ep].wins++;  }
    else           { assetMap[a].losses++; pathMap[ep].losses++; }
  });
  const byAsset = Object.values(assetMap).sort((a, b) => a.asset.localeCompare(b.asset));
  const byPath  = Object.values(pathMap).sort((a, b) => a.entry_path.localeCompare(b.entry_path));

  _updateEquityChart(equityCurvePoints);
  _updateDailyChart(daily);
  _updateBreakdownChart(assetChart, byAsset, "asset");
  _updateBreakdownChart(entrypathChart, byPath, "entry_path");
}

function _updateEquityChart(curve) {
  if (!equityChart) return;
  equityChart.data.labels = curve.map(p => fmtDateLabel(p.timestamp));
  equityChart.data.datasets[0].data = curve.map(p => p.cumulative_pnl);
  equityChart.data.datasets[0].pointBackgroundColor = curve.map(p => p.pnl >= 0 ? GREEN : RED);
  equityChart.update("none");
}

function _updateDailyChart(daily) {
  if (!dailyChart) return;
  dailyChart.data.labels = daily.map(d => d.label);
  dailyChart.data.datasets[0].data = daily.map(d => d.pnl);
  dailyChart.data.datasets[0].backgroundColor = daily.map(d => d.pnl >= 0 ? GREEN_BG : RED_BG);
  dailyChart.data._raw = daily;  // stash for tooltip
  dailyChart.update("none");
}

function _updateBreakdownChart(chart, rows, labelKey) {
  if (!chart) return;
  chart.data.labels = rows.map(r => r[labelKey]);
  chart.data.datasets[0].data = rows.map(r => r.pnl);
  chart.data.datasets[0].backgroundColor = rows.map(r => r.pnl >= 0 ? GREEN_BG : RED_BG);
  chart.data._raw = rows;  // stash for tooltip
  chart.update("none");
}

// ── Intraday helpers ──────────────────────────────────────────────────────────
function updateHeatmap(buckets) {
  const container = $("hour-heatmap");
  if (!container) return;

  const avgPnls = buckets.map(b => b.avg_pnl);
  const maxPos  = Math.max(...avgPnls.filter(v => v > 0), 0.001);
  const maxNeg  = Math.abs(Math.min(...avgPnls.filter(v => v < 0), -0.001));

  container.innerHTML = buckets.map(b => {
    const isPos  = b.avg_pnl > 0;
    const isNeg  = b.avg_pnl < 0;
    const alpha  = isPos
      ? Math.min(0.85, (b.avg_pnl / maxPos) * 0.75 + 0.15)
      : isNeg
        ? Math.min(0.85, (Math.abs(b.avg_pnl) / maxNeg) * 0.75 + 0.15)
        : 0;
    const bg = isPos
      ? `rgba(63,185,80,${alpha.toFixed(2)})`
      : isNeg
        ? `rgba(248,81,73,${alpha.toFixed(2)})`
        : "var(--bg3)";
    const wrText = b.count > 0 ? (b.win_rate * 100).toFixed(0) + "%" : "—";
    const avgText = b.count > 0
      ? (b.avg_pnl >= 0 ? "+" : "") + b.avg_pnl.toFixed(2)
      : "";
    const title = b.count > 0
      ? `${b.hour}h UTC\n${b.count} trades · WR ${wrText}\nAvg ${avgText}`
      : `${b.hour}h UTC\nNo data`;
    return `<div class="hour-cell" style="background:${bg}" title="${title}">
      <span class="hc-hour">${String(b.hour).padStart(2, "0")}h</span>
      <span class="hc-wr">${wrText}</span>
      <span class="hc-avg">${avgText}</span>
    </div>`;
  }).join("");
}

function updateRollingWR(curve) {
  if (!rollingWrChart || !curve || !curve.length) return;
  const w = activeWrWindow;
  const display = curve.slice(-300);  // show last 300 trades max
  const baseline = curve.filter(p => p.pnl > 0).length / curve.length;

  const rollingData = display.map((_, i) => {
    const start  = Math.max(0, i - w + 1);
    const window = display.slice(start, i + 1);
    return window.filter(p => p.pnl > 0).length / window.length;
  });

  const labels = display.map((_, i) => curve.length - display.length + i + 1);

  rollingWrChart.data.labels = labels;
  rollingWrChart.data.datasets[0].data = rollingData;
  rollingWrChart.data.datasets[0].label = `Rolling ${w}`;
  rollingWrChart.data.datasets[1].data = display.map(() => baseline);
  rollingWrChart.update("none");
}

async function fetchIntraday() {
  try {
    const r = await fetch("/api/analytics/intraday");
    const d = await r.json();

    updateHeatmap(d.hour_buckets);

    // Exit donut
    if (exitDonutChart) {
      const er = d.exit_reasons_today;
      exitDonutChart.data.datasets[0].data = [
        er.resolved || 0, er.trail_stop || 0, er.stop_loss || 0,
        er.signal_reversed || 0, er.other || 0,
      ];
      exitDonutChart.update("none");
    }
    const countEl = $("donut-count");
    if (countEl) countEl.textContent = d.today_trade_count ?? "—";

    // OBI cap card
    const capEl = $("flt-obi-capped");
    if (capEl) capEl.textContent = d.obi_capped_today ?? 0;

  } catch (e) { console.warn("fetchIntraday:", e); }
}

// ── Helpers ───────────────────────────────────────────────────────────────────
const fmt = (n, decimals = 2) => {
  const v = parseFloat(n) || 0;
  const s = Math.abs(v).toFixed(decimals);
  return (v >= 0 ? "+" : "-") + s;
};

const fmtPrice = n => (parseFloat(n) || 0).toFixed(4);

const colorClass = n => parseFloat(n) >= 0 ? "pos" : "neg";

const ts = t => new Date(t * 1000).toLocaleTimeString();

const badge = (text, cls) => `<span class="badge badge-${cls}">${text}</span>`;

function dirArrow(metaJson, momentum) {
  // 1. Plain direction string from trades.direction column
  if (metaJson === "UP")   return '<span class="dir-up">&#8679;</span>';
  if (metaJson === "DOWN") return '<span class="dir-down">&#8681;</span>';
  // 2. metadata_json.direction (open positions — JSON string)
  if (metaJson) {
    try {
      const m = JSON.parse(metaJson);
      if (m.direction === "UP")   return '<span class="dir-up">&#8679;</span>';
      if (m.direction === "DOWN") return '<span class="dir-down">&#8681;</span>';
    } catch(e) {}
  }
  // 3. momentum_at_entry sign (fallback for old trades without direction column)
  if (momentum != null && momentum !== 0) {
    return momentum > 0
      ? '<span class="dir-up">&#8679;</span>'
      : '<span class="dir-down">&#8681;</span>';
  }
  return '<span class="dir-neutral">—</span>';
}

function stratBadge(name) {
  const colors = {
    latency_arb: "blue",
    market_maker: "purple",
    ai_sentiment: "yellow",
    copy_trader: "green",
  };
  return colors[name] || "blue";
}

// ── Update functions ──────────────────────────────────────────────────────────
function updateMetrics(data) {
  const daily = data.daily_pnl || 0;
  const cum = data.cumulative_pnl || 0;
  const openVal = data.open_value || 0;
  const risk = data.risk || {};

  $("daily-pnl").textContent = fmt(daily) + " USDC";
  $("daily-pnl").className = "value " + colorClass(daily);

  $("cumulative-pnl").textContent = fmt(cum) + " USDC";
  $("cumulative-pnl").className = "value " + colorClass(cum);

  $("open-value").textContent = fmtPrice(openVal) + " USDC";

  const openOrders = (risk.open_orders || 0);
  $("open-orders").textContent = openOrders + " / " + (risk.max_open_orders || 20);

  const halted = risk.halted === true;
  $("halted-banner").classList.toggle("visible", halted);
  const lossUsed = Math.max(0, -(risk.daily_pnl || 0));
  const cap = risk.daily_loss_cap || 300;
  $("daily-loss").textContent = lossUsed.toFixed(2) + " / " + cap.toFixed(2) + " USDC";
  $("daily-loss").className = "value " + (lossUsed > cap * 0.75 ? "neg" : lossUsed > 0 ? "neutral" : "pos");
}


function updatePositions(positions) {
  const tbody = $("positions-tbody");
  if (!positions || !positions.length) {
    tbody.innerHTML = '<tr><td colspan="7" style="color:var(--muted);text-align:center">No open positions</td></tr>';
    return;
  }
  tbody.innerHTML = positions.map(p => {
    const pnl = p.unrealized_pnl || 0;
    const sideCls = p.side === "BUY" ? "green" : "red";
    return `<tr>
      <td>${badge(p.strategy, stratBadge(p.strategy))}</td>
      <td style="max-width:260px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${p.question}">${p.question || p.market_id}</td>
      <td>${badge(p.side, sideCls)} ${dirArrow(p.metadata_json, null)}</td>
      <td>${fmtPrice(p.size)}</td>
      <td>${fmtPrice(p.entry_price)}</td>
      <td>${fmtPrice(p.current_price)}</td>
      <td class="${colorClass(pnl)}">${fmt(pnl)}</td>
    </tr>`;
  }).join("");
}

// ── REST fetches ──────────────────────────────────────────────────────────────
async function fetchPnL() {
  try {
    const r = await fetch("/api/pnl");
    const data = await r.json();
    $("win-rate").textContent = ((data.win_rate || 0) * 100).toFixed(1) + "%";
    $("total-trades").textContent = data.total_trades || 0;
  } catch (e) { console.warn("fetchPnL:", e); }
}

async function fetchAnalytics() {
  try {
    const r = await fetch("/api/analytics");
    analyticsData = await r.json();
    applyAnalyticsRange(analyticsData, activeRange);
    updateRollingWR(analyticsData.equity_curve);
  } catch (e) { console.warn("fetchAnalytics:", e); }
}

async function fetchOrders() {
  try {
    const r = await fetch("/api/orders");
    const orders = await r.json();
    const tbody = $("orders-tbody");
    if (!orders.length) {
      tbody.innerHTML = '<tr><td colspan="7" style="color:var(--muted);text-align:center">No trades yet</td></tr>';
      return;
    }
    const statusCls = { open: "blue", filled: "green", closed: "green", cancelled: "red", dry_run: "yellow" };
    tbody.innerHTML = orders.slice(0, 30).map(o => {
      const pnl = o.pnl || 0;
      const exitTag = o.exit_reason ? `<span style="color:var(--muted);font-size:10px"> · ${o.exit_reason}</span>` : "";
      return `<tr>
        <td>${ts(o.timestamp)}</td>
        <td>${badge(o.strategy, stratBadge(o.strategy))}</td>
        <td style="max-width:200px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${o.question || o.market_id}${exitTag}</td>
        <td>${badge(o.side, o.side === "BUY" ? "green" : "red")} ${dirArrow(o.direction || "", o.momentum_at_entry)}</td>
        <td>${fmtPrice(o.fill_price || o.price)}</td>
        <td>${badge(o.status, statusCls[o.status] || "yellow")}</td>
        <td class="${colorClass(pnl)}">${fmt(pnl)}</td>
      </tr>`;
    }).join("");
  } catch (e) { console.warn("fetchOrders:", e); }
}

async function fetchLogs() {
  try {
    const r = await fetch("/api/logs");
    const lines = await r.json();
    $("log-box").textContent = lines.join("\n");
    $("log-box").scrollTop = $("log-box").scrollHeight;
  } catch (e) { console.warn("fetchLogs:", e); }
}

async function fetchWallet() {
  try {
    const r = await fetch("/api/wallet");
    const d = await r.json();
    const el = $("wallet-balance");
    if (!el) return;
    if (d.balance !== null && d.balance !== undefined) {
      el.textContent = "$" + d.balance.toFixed(2) + " USDC";
      el.className = "value " + (d.balance > 0 ? "pos" : "neg");
    } else {
      el.textContent = "— USDC";
      el.className = "value neutral";
    }
  } catch (e) { console.warn("fetchWallet:", e); }
}

// ── Kill / Resume ─────────────────────────────────────────────────────────────
$("kill-btn").addEventListener("click", async () => {
  if (!confirm("Activate kill switch? This will cancel ALL open orders.")) return;
  try {
    const r = await fetch("/api/kill", { method: "POST" });
    const data = await r.json();
    alert(data.message || "Kill switch activated");
  } catch (e) { alert("Error: " + e); }
});

$("resume-btn").addEventListener("click", async () => {
  try {
    const r = await fetch("/api/resume", { method: "POST" });
    const data = await r.json();
    alert(data.message || "Bot resumed");
  } catch (e) { alert("Error: " + e); }
});

// ── WebSocket live updates ────────────────────────────────────────────────────
function connectWS() {
  const ws = new WebSocket(`ws://${location.host}/ws/live`);
  const statusEl = $("connection-status");

  ws.onopen = () => {
    statusEl.textContent = "● LIVE";
    statusEl.className = "live";
    // Send ping every 20s to keep alive
    setInterval(() => ws.readyState === 1 && ws.send("ping"), 20000);
  };

  ws.onmessage = e => {
    try {
      const data = JSON.parse(e.data);
      updateMetrics(data);
      if (data.positions) updatePositions(data.positions);
    } catch { }
  };

  ws.onclose = () => {
    statusEl.textContent = "○ DISCONNECTED";
    statusEl.className = "";
    setTimeout(connectWS, 3000); // reconnect
  };

  ws.onerror = () => ws.close();
}

// ── Strategy status pills ─────────────────────────────────────────────────────
function renderStrategyPills() {
  const strategies = [
    { name: "latency_arb", label: "Latency Arb (SOL/XRP/BTC/ETH)" },
  ];

  const container = $("strategy-status");
  container.innerHTML = strategies.map(s => `
    <div class="strategy-pill">
      <span class="dot running" id="dot-${s.name}"></span>
      ${s.label}
    </div>
  `).join("");
}

// ── Polling fallbacks ─────────────────────────────────────────────────────────
async function pollAll() {
  await Promise.allSettled([fetchPnL(), fetchAnalytics(), fetchOrders(), fetchLogs()]);
}

// ── Latency Arb stats (filter counters + ML shadow + regime) ─────────────────
async function fetchLatencyArbStats() {
  try {
    const r = await fetch("/api/latency_arb/stats");
    const d = await r.json();

    // Regime + no-trade streak
    const regime = $("regime-label");
    if (regime) {
      regime.textContent = d.regime || "—";
      regime.className = "value " + (
        d.regime && d.regime.includes("Overnight") ? "neg" :
        d.regime && d.regime.includes("Afternoon") ? "pos" : "neutral"
      );
    }
    const noTradeEl = $("no-trade-hours");
    if (noTradeEl) {
      const h = d.hours_since_last_trade;
      noTradeEl.textContent = h != null ? h + "h" : "—";
      noTradeEl.className = "value " + (h != null && h > 12 ? "neg" : h != null && h < 4 ? "pos" : "neutral");
    }

    // Filter rejection counters
    const rej = d.filter_rejections || {};
    const setCard = (id, val) => { const el = $(id); if (el) el.textContent = val ?? 0; };
    setCard("flt-total",        d.total_rejected);
    setCard("flt-price-window", rej.price_window || 0);
    setCard("flt-no-signal",    rej.no_signal_confirmation || 0);
    setCard("flt-momentum",     rej.weak_momentum || 0);
    setCard("flt-circuit",      rej.circuit_breaker || 0);
    setCard("flt-consec",       rej.consec_loss_gate || 0);
    setCard("flt-ca",           rej.ca_not_aligned || 0);
    setCard("flt-regime",       rej.regime_gate || 0);
    setCard("flt-capacity",     rej.capacity_full || 0);
    setCard("flt-trend",        rej.trend_blocked || 0);

    // Asset status (enabled/disabled)
    const assetStatus = d.asset_status || {};
    const setAsset = (id, enabled) => {
      const el = $(id); if (!el) return;
      el.textContent = enabled ? "ENABLED" : "disabled";
      el.className = "value " + (enabled ? "pos" : "neutral");
    };
    setAsset("asset-sol", assetStatus.SOL);
    setAsset("asset-xrp", assetStatus.XRP);
    setAsset("asset-btc", assetStatus.BTC);
    setAsset("asset-eth", assetStatus.ETH);

    // ML shadow panel
    const ml = d.ml || {};
    const setMl = (id, val, cls) => {
      const el = $(id); if (!el) return;
      el.textContent = val ?? "—";
      if (cls) el.className = "value " + cls;
    };

    const auc = parseFloat(ml.cv_roc_auc) || 0;
    setMl("ml-auc", auc ? auc.toFixed(3) : "—", auc >= 0.60 ? "pos" : auc >= 0.55 ? "neutral" : "neg");

    const aftAuc = parseFloat(ml.afternoon_auc) || 0;
    setMl("ml-afternoon-auc", aftAuc ? aftAuc.toFixed(3) : "—", aftAuc >= 0.58 ? "pos" : aftAuc >= 0.52 ? "neutral" : "neg");

    setMl("ml-n-trades", ml.n_trades ?? "—", "neutral");
    const wr = parseFloat(ml.win_rate) || 0;
    setMl("ml-wr", wr ? (wr * 100).toFixed(1) + "%" : "—", wr >= 0.55 ? "pos" : "neutral");

    const gateEnabled = ml.gate_enabled === true;
    setMl("ml-gate", gateEnabled ? "ACTIVE" : "Shadow", gateEnabled ? "pos" : "neutral");

    const trainedAt = ml.trained_at ? ml.trained_at.toString().slice(0, 16).replace("T", " ") : "—";
    setMl("ml-trained-at", trainedAt, "neutral");

  } catch (e) { console.warn("fetchLatencyArbStats:", e); }
}

// ── Live Config panel ─────────────────────────────────────────────────────────
async function fetchLiveConfig() {
  try {
    const r = await fetch("/api/config");
    const d = await r.json();
    const base = $("lc-base-size");
    const max  = $("lc-max-size");
    const cap  = $("lc-daily-cap");
    if (base && d.LAB_BASE_SIZE_USDC != null) base.value = d.LAB_BASE_SIZE_USDC;
    if (max  && d.MAX_POSITION_SIZE_USDC != null) max.value  = d.MAX_POSITION_SIZE_USDC;
    if (cap  && d.DAILY_LOSS_CAP_USDC != null) cap.value  = d.DAILY_LOSS_CAP_USDC;
  } catch (e) { console.warn("fetchLiveConfig:", e); }
}

async function applyLiveConfig() {
  const base = parseFloat($("lc-base-size").value);
  const max  = parseFloat($("lc-max-size").value);
  const cap  = parseFloat($("lc-daily-cap").value);
  const statusEl = $("lc-status");

  const payload = {};
  if (!isNaN(base) && base > 0) payload.LAB_BASE_SIZE_USDC = base;
  if (!isNaN(max)  && max  > 0) payload.MAX_POSITION_SIZE_USDC = max;
  if (!isNaN(cap)  && cap  > 0) payload.DAILY_LOSS_CAP_USDC = cap;

  if (Object.keys(payload).length === 0) {
    statusEl.textContent = "Nothing to apply";
    statusEl.className = "lc-status err";
    return;
  }

  try {
    const r = await fetch("/api/config", {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const d = await r.json();
    const applied = Object.keys(d.applied || {});
    const rejected = Object.keys(d.rejected || {});
    if (applied.length > 0 && rejected.length === 0) {
      statusEl.textContent = "✓ Applied";
      statusEl.className = "lc-status ok";
    } else if (rejected.length > 0) {
      statusEl.textContent = `✗ Rejected: ${rejected.join(", ")}`;
      statusEl.className = "lc-status err";
    }
    setTimeout(() => { statusEl.textContent = ""; statusEl.className = "lc-status"; }, 4000);
  } catch (e) {
    statusEl.textContent = "✗ Error";
    statusEl.className = "lc-status err";
  }
}

const _lcApplyBtn = $("lc-apply-btn");
if (_lcApplyBtn) _lcApplyBtn.addEventListener("click", applyLiveConfig);

// ── Boot ──────────────────────────────────────────────────────────────────────
initAnalyticsCharts();
renderStrategyPills();
connectWS();
pollAll();
fetchLatencyArbStats();
fetchIntraday();
fetchLiveConfig();
fetchWallet();

// Slower polls for orders/logs (WS handles positions + metrics)
setInterval(fetchOrders, 10000);
setInterval(fetchLogs, 15000);
setInterval(fetchPnL, 30000);
setInterval(fetchAnalytics, 60000);
setInterval(fetchIntraday, 30000);

// Latency arb stats (filter counters, ML shadow, regime)
setInterval(fetchLatencyArbStats, 60000);

// Wallet balance — every 30s
setInterval(fetchWallet, 30000);

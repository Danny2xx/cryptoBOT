"""Browser dashboard (E5-US1): positions, per-strategy and aggregate P&L, signals,
fills, rejects, feed health and kill-switch state. Refreshes itself every 2s.

Served by the live/paper runner at http://127.0.0.1:8080 (DASHBOARD_HOST to change
the bind address, e.g. 0.0.0.0 inside Docker). Read-only: it cannot place orders.
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>CTB dashboard</title>
<style>
:root { color-scheme: light dark; --line: #8884; --muted: #8889; }
* { box-sizing: border-box; }
body { font: 14px/1.45 system-ui, sans-serif; margin: 0; padding: 1.25rem;
  max-width: 1280px; margin-inline: auto; }
header { display: flex; gap: 1rem; align-items: baseline; flex-wrap: wrap; }
h1 { font-size: 1.15rem; margin: 0; }
h2 { font-size: .95rem; margin: 1.4rem 0 .4rem; }
.muted { color: var(--muted); }
.banner { padding: .6rem .8rem; border-radius: 6px; margin: .8rem 0;
  font-weight: 600; }
.halt { background: #dc262622; border: 1px solid #dc2626; }
.ok { background: #05966918; border: 1px solid #05966966; }
.tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: .6rem; }
.tile { border: 1px solid var(--line); border-radius: 6px; padding: .55rem .7rem; }
.tile b { display: block; font-size: 1.2rem; font-variant-numeric: tabular-nums; }
table { border-collapse: collapse; width: 100%; font-size: 13px; }
th, td { padding: 5px 7px; border-bottom: 1px solid var(--line); text-align: left;
  vertical-align: top; }
th { font-weight: 600; }
.n { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
.pos { color: #059669; } .neg { color: #dc2626; }
.grid2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(420px, 1fr));
  gap: 0 1.5rem; }
</style></head><body>
<header><h1>Crypto Trading Bot</h1><span id="mode" class="muted"></span>
<span id="updated" class="muted"></span></header>
<div id="banner"></div>
<div class="tiles" id="tiles"></div>
<h2>Strategies</h2><table id="books"></table>
<div class="grid2">
<div><h2>Recent fills</h2><table id="fills"></table></div>
<div><h2>Signals and risk rejects</h2><table id="signals"></table></div>
<div><h2>Open orders</h2><table id="orders"></table></div>
<div><h2>Feed health</h2><table id="feeds"></table></div>
</div>
<script>
const f2 = v => v == null ? "-" : Number(v).toLocaleString(undefined,
  {minimumFractionDigits: 2, maximumFractionDigits: 2});
const pct = v => v == null ? "-" : (v * 100).toFixed(2) + "%";
const cls = v => v > 0 ? "pos" : v < 0 ? "neg" : "";
const esc = s => String(s ?? "").replace(/[&<>"]/g,
  c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
function table(el, head, rows) {
  document.getElementById(el).innerHTML = "<thead><tr>" + head.map(h =>
    `<th class="${h[1] || ""}">${h[0]}</th>`).join("") + "</tr></thead><tbody>" +
    (rows.length ? rows.join("") : `<tr><td class="muted" colspan="${head.length}">
    none yet</td></tr>`) + "</tbody>";
}
async function tick() {
  let s;
  try { s = await (await fetch("api/state")).json(); }
  catch (e) { document.getElementById("updated").textContent = "connection lost";
    return; }
  const p = s.engine.portfolio;
  document.getElementById("mode").textContent = `mode: ${s.mode} · venue: ${s.venue}`;
  document.getElementById("updated").textContent =
    "updated " + new Date().toLocaleTimeString();
  const halted = s.engine.halted || s.kill_switch;
  document.getElementById("banner").innerHTML = halted
    ? `<div class="banner halt">HALTED: ${esc(s.engine.halt_reason ||
       (s.kill_switch && s.kill_switch.reason))}</div>`
    : `<div class="banner ok">Trading active</div>`;
  const prices = Object.entries(s.engine.prices).map(([k, v]) =>
    `<div class="tile">${esc(k)}<b>${f2(v)}</b></div>`).join("");
  document.getElementById("tiles").innerHTML =
    `<div class="tile">Equity<b>${f2(p.equity)}</b></div>` +
    `<div class="tile">P&amp;L<b class="${cls(p.pnl)}">${f2(p.pnl)}</b></div>` +
    `<div class="tile">Exposure<b>${f2(p.exposure)}</b></div>` +
    `<div class="tile">Drawdown<b>${pct(p.drawdown)}</b></div>` +
    `<div class="tile">Today<b class="${cls(p.daily_change)}">` +
    `${pct(p.daily_change)}</b></div>` + prices;
  table("books", [["Strategy"], ["Type"], ["Equity", "n"], ["P&L", "n"],
    ["Realized", "n"], ["Unrealized", "n"], ["Positions"], ["Fees+gas", "n"],
    ["Fills", "n"]],
    Object.entries(p.books).map(([k, b]) => `<tr><td>${esc(k)}</td>
    <td>${esc((s.engine.strategies[k] || {}).type)}</td>
    <td class="n">${f2(b.equity)}</td><td class="n ${cls(b.pnl)}">${f2(b.pnl)}</td>
    <td class="n">${f2(b.realized_pnl)}</td><td class="n">${f2(b.unrealized_pnl)}</td>
    <td>${Object.entries(b.positions).map(([q, v]) =>
      esc(q) + " " + Number(v).toPrecision(5)).join("<br>") || "flat"}</td>
    <td class="n">${f2(b.fees_paid + b.gas_paid)}</td>
    <td class="n">${b.trades}</td></tr>`));
  table("fills", [["Time"], ["Strategy"], ["Side"], ["Qty", "n"], ["Price", "n"]],
    s.fills.map(e => `<tr><td>${esc(e.ts.slice(11, 19))}</td><td>${esc(e.strategy)}
    </td><td>${esc(e.side)}</td><td class="n">${Number(e.fill_qty).toPrecision(5)}
    </td><td class="n">${f2(e.fill_price)}</td></tr>`));
  table("signals", [["Time"], ["Kind"], ["Strategy"], ["Detail"]],
    s.signals.map(e => `<tr><td>${esc(e.ts.slice(11, 19))}</td><td>${esc(e.kind)}
    </td><td>${esc(e.strategy)}</td><td>${esc(e.side || "")} ${esc(e.reason || "")}
    ${e.reasons ? "<br><span class=neg>" + esc(e.reasons.join("; ")) + "</span>" : ""}
    ${esc(e.error || "")}</td></tr>`));
  table("orders", [["Strategy"], ["Side"], ["Qty", "n"], ["Limit", "n"]],
    s.engine.open_orders.map(o => `<tr><td>${esc(o.strategy)}</td><td>${esc(o.side)}
    </td><td class="n">${Number(o.qty).toPrecision(5)}</td>
    <td class="n">${f2(o.limit_price)}</td></tr>`));
  table("feeds", [["Feed"], ["Age (s)", "n"], ["Status"]],
    Object.entries(s.feeds).map(([k, v]) => `<tr><td>${esc(k)}</td>
    <td class="n">${v.age_seconds}</td><td class="${v.stale ? "neg" : "pos"}">
    ${v.stale ? "STALE" : "ok"}</td></tr>`));
}
tick(); setInterval(tick, 2000);
</script></body></html>"""


def make_handler(state: Callable[[], dict[str, Any]]) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - http.server API
            if self.path in ("/", "/index.html"):
                body, ctype = PAGE.encode(), "text/html; charset=utf-8"
            elif self.path == "/api/state":
                body = json.dumps(state(), default=str).encode()
                ctype = "application/json"
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: Any) -> None:
            pass

    return Handler


def serve(
    state: Callable[[], dict[str, Any]], host: str = "127.0.0.1", port: int = 8080
) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), make_handler(state))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server

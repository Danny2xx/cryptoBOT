"""Backtest / paper reports per strategy (E5-US3).

Writes, into one output folder:
    report.md        comparison table vs. baselines, notes, sensitivity table
    report.html      the same, with equity curves (inline SVG, no JS needed)
    trades_<name>.csv  full trade log per strategy
    equity.csv       equity curve of every strategy, one column each
"""

import csv
import html
from pathlib import Path
from typing import Any

from backtest.runner import BacktestResult

COLUMNS = [
    ("total_return", "Total return", "{:+.1%}"),
    ("annual_return", "Annual return", "{:+.1%}"),
    ("sharpe", "Sharpe", "{:.2f}"),
    ("max_drawdown", "Max drawdown", "{:.1%}"),
    ("win_rate", "Win rate", "{:.0%}"),
    ("closed_trades", "Closed trades", "{:d}"),
    ("fills", "Fills", "{:d}"),
    ("fees", "Fees", "{:,.2f}"),
    ("gas", "Gas", "{:,.2f}"),
    ("end_equity", "End equity", "{:,.2f}"),
]

PALETTE = ["#2563eb", "#d97706", "#059669", "#dc2626", "#7c3aed", "#6b7280", "#0891b2"]


def _fmt(key: str, fmt: str, value: Any) -> str:
    if key in ("closed_trades", "fills"):
        value = int(value)
    return fmt.format(value)


def metrics_table_md(results: list[BacktestResult]) -> str:
    head = "| Strategy | Type | " + " | ".join(c[1] for c in COLUMNS) + " |"
    sep = "|" + "---|" * (len(COLUMNS) + 2)
    rows = [
        f"| {r.name} | {r.type} | "
        + " | ".join(_fmt(k, f, r.metrics[k]) for k, _, f in COLUMNS)
        + " |"
        for r in results
    ]
    return "\n".join([head, sep, *rows])


def sensitivity_md(title: str, rows: list[dict[str, Any]], params: list[str]) -> str:
    if not rows:
        return ""
    keys = params + ["total_return", "sharpe", "max_drawdown", "closed_trades"]
    lines = [f"### Parameter sensitivity: {title}", ""]
    lines.append("| " + " | ".join(keys) + " |")
    lines.append("|" + "---|" * len(keys))
    for r in rows:
        cells = []
        for k in keys:
            v = r[k]
            if k in ("total_return", "max_drawdown"):
                cells.append(f"{v:+.1%}" if k == "total_return" else f"{v:.1%}")
            elif k == "sharpe":
                cells.append(f"{v:.2f}")
            else:
                cells.append(str(v))
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def _svg_equity(results: list[BacktestResult], width=900, height=320) -> str:
    curves = [r for r in results if r.equity]
    if not curves:
        return ""
    norm = [[e / r.equity[0] for e in r.equity] for r in curves]
    lo = min(min(c) for c in norm)
    hi = max(max(c) for c in norm)
    hi = hi if hi > lo else lo + 1
    pad = 40
    n = max(len(c) for c in norm)

    def xy(i: int, v: float) -> str:
        x = pad + (width - 2 * pad) * i / max(n - 1, 1)
        y = height - pad - (height - 2 * pad) * (v - lo) / (hi - lo)
        return f"{x:.1f},{y:.1f}"

    parts = [
        f'<svg viewBox="0 0 {width} {height}" role="img" '
        'aria-label="Equity curves, normalized to 1.0 at start" '
        'style="width:100%;height:auto;font:12px system-ui">'
    ]
    for frac in (0, 0.5, 1):
        v = lo + (hi - lo) * frac
        y = height - pad - (height - 2 * pad) * frac
        parts.append(
            f'<line x1="{pad}" x2="{width - pad}" y1="{y:.1f}" y2="{y:.1f}" '
            'stroke="currentColor" stroke-opacity="0.12"/>'
            f'<text x="4" y="{y + 4:.1f}" fill="currentColor">{v:.2f}x</text>'
        )
    for i, (r, c) in enumerate(zip(curves, norm)):
        step = max(1, len(c) // 600)
        pts = " ".join(xy(j, v) for j, v in enumerate(c) if j % step == 0)
        color = PALETTE[i % len(PALETTE)]
        parts.append(
            f'<polyline fill="none" stroke="{color}" stroke-width="1.6" points="{pts}">'
            f"<title>{html.escape(r.name)}</title></polyline>"
        )
    parts.append("</svg>")
    legend = " ".join(
        f'<span style="color:{PALETTE[i % len(PALETTE)]}">&#9632;</span> '
        f"{html.escape(r.name)}"
        for i, r in enumerate(curves)
    )
    return "".join(parts) + f'<p style="font-size:13px">{legend}</p>'


def write(
    out_dir: Path,
    results: list[BacktestResult],
    title: str,
    notes: list[str],
    sensitivity_sections: list[str] | None = None,
) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    for r in results:
        with open(out_dir / f"trades_{r.name}.csv", "w", newline="") as f:
            if r.trades:
                dw = csv.DictWriter(f, fieldnames=list(r.trades[0]))
                dw.writeheader()
                dw.writerows(r.trades)
    with open(out_dir / "equity.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["timestamp", "price"] + [r.name for r in results])
        base = results[0]
        for i, ts in enumerate(base.timestamps):
            w.writerow(
                [ts.isoformat(), base.prices[i]]
                + [r.equity[i] if i < len(r.equity) else "" for r in results]
            )

    sens = "\n\n".join(s for s in (sensitivity_sections or []) if s)
    md = "\n".join(
        [
            f"# {title}",
            "",
            *[f"- {n}" for n in notes],
            "",
            "## Results",
            "",
            metrics_table_md(results),
            "",
            "Trade logs: `trades_<strategy>.csv`. Equity curves: `equity.csv`, "
            "`report.html`.",
            "",
            sens,
        ]
    )
    (out_dir / "report.md").write_text(md, encoding="utf-8")

    table_rows = "".join(
        "<tr><td>"
        + html.escape(r.name)
        + "</td><td>"
        + html.escape(r.type)
        + "</td>"
        + "".join(
            f'<td class="n">{_fmt(k, f, r.metrics[k])}</td>' for k, _, f in COLUMNS
        )
        + "</tr>"
        for r in results
    )
    head = "".join(f'<th class="n">{c[1]}</th>' for c in COLUMNS)
    notes_html = "".join(f"<li>{html.escape(n)}</li>" for n in notes)
    sens_html = "<pre>" + html.escape(sens) + "</pre>" if sens else ""
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<style>
:root {{ color-scheme: light dark; }}
body {{ font: 15px/1.5 system-ui, sans-serif; max-width: 1100px; margin: 2rem auto;
  padding: 0 1rem; }}
table {{ border-collapse: collapse; width: 100%; font-size: 13px; }}
th, td {{ padding: 6px 8px; border-bottom: 1px solid #8884; text-align: left; }}
.n {{ text-align: right; font-variant-numeric: tabular-nums; }}
pre {{ overflow-x: auto; font-size: 12px; }}
</style></head><body>
<h1>{html.escape(title)}</h1><ul>{notes_html}</ul>
<h2>Equity curves (normalized)</h2>{_svg_equity(results)}
<h2>Results</h2><table><thead><tr><th>Strategy</th><th>Type</th>{head}</tr></thead>
<tbody>{table_rows}</tbody></table>
{sens_html}
</body></html>"""
    (out_dir / "report.html").write_text(page, encoding="utf-8")
    return out_dir / "report.md"

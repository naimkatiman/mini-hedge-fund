"""A 1200 x 630 picture of the long replays, sized for link previews and social posts.

Plain SVG built from the State JSON ``robustness`` object (standard library only). The dashboard
offers it as a download (SVG or PNG), ``--export`` writes it beside the published page, and
``--long-replay --card FILE`` writes it from the terminal.
"""

from __future__ import annotations

from datetime import datetime
from xml.sax.saxutils import escape

REPO = "github.com/naimkatiman/mini-hedge-fund"
W, H = 1200, 630
BG, CARD, LINE = "#0f1415", "#161c1e", "#2a3134"
TEXT, TEXT2 = "#eef2f1", "#9aa6a5"
UP, DOWN, HOLD = "#3fcf8e", "#f0706a", "#8f9ca3"
FONT = "Inter, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif"
CANDLES = {"15m": "15-min candles", "1h": "hourly candles", "4h": "4-hour candles", "1d": "daily candles"}
PLAIN = {"trend": "Trend follower", "meanrev": "Dip buyer", "trend1d": "Trend follower",
         "breakout1d": "Breakout buyer"}


def _t(x, y, text, size, color=TEXT, weight=400, anchor="start"):
    return (f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" fill="{color}" '
            f'text-anchor="{anchor}">{escape(str(text))}</text>')


def _pct(value: float) -> str:
    return f"{value:+.1f}%".replace("-", "\u2212")


def headline(robustness: dict) -> str:
    tally = robustness.get("strategies") or []
    if not tally or not robustness.get("periods"):
        return "Do simple trading rules beat buy-and-hold?"
    best = max(tally, key=lambda row: (row["beat"], row.get("edge_points", 0)))
    name = PLAIN.get(best["id"], best["name"])
    if best["beat"] == best["of"]:
        return f"{name} beat buy-and-hold every time"
    if best["beat"] == 0:
        return "Buy-and-hold beat both robots every time"
    return f"{name} beat buy-and-hold in {best['beat']} of {best['of']} tests"


def share_card_svg(state: dict) -> str:
    rb = state.get("robustness") or {}
    periods = rb.get("periods") or []
    strategies = [s["id"] for s in state.get("strategies", [])] or ["trend", "meanrev"]
    names = {s["id"]: PLAIN.get(s["id"], s.get("name", s["id"])) for s in state.get("strategies", [])}
    demo = state.get("mode") == "demo"
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" '
           f'font-family="{FONT}">', f'<rect width="{W}" height="{H}" fill="{BG}"/>']
    out.append(_t(64, 92, "MINI HEDGE FUND" + ("  \u00b7  DEMO PRICES" if demo else ""), 22, TEXT2, 650))
    out.append(_t(64, 148, headline(rb), 40, TEXT, 750))
    subtitle = "Same rules, fees and slippage, replayed on " + ("made-up" if demo else "real Kraken") + " prices"
    out.append(_t(64, 190, subtitle, 22, TEXT2))

    # one row per period: label, then a bar for buy-and-hold and each robot on one shared scale
    top, row_h, label_w = 236, 78, 250
    bar_x, bar_w = 64 + label_w, W - 64 - (64 + label_w) - 270
    values = [abs(p["benchmark_return_pct"]) for p in periods]
    values += [abs(s["return_pct"]) for p in periods for s in p["strategies"]]
    reach = max(values + [1.0])
    zero = bar_x + bar_w / 2
    out.append(f'<rect x="40" y="{top - 22}" width="{W - 80}" height="{max(1, len(periods)) * row_h + 24}" '
               f'rx="22" fill="{CARD}" stroke="{LINE}"/>')
    for i, period in enumerate(periods[:4]):
        y = top + i * row_h
        out.append(_t(64, y + 30, period["span"], 28, TEXT, 700))
        out.append(_t(64, y + 56, CANDLES.get(period["timeframe"], period["timeframe"]), 19, TEXT2))
        rows = [("Hold", period["benchmark_return_pct"], HOLD)]
        for sid in strategies:
            row = next((s for s in period["strategies"] if s["id"] == sid), None)
            if row:
                rows.append((names.get(sid, sid), row["return_pct"], UP if row["beat_hold"] else DOWN))
        bh = 14
        for j, (who, value, color) in enumerate(rows):
            by = y + 10 + j * (bh + 6)
            width = max(2.0, abs(value) / reach * (bar_w / 2))
            x = zero if value >= 0 else zero - width
            out.append(f'<rect x="{x:.1f}" y="{by}" width="{width:.1f}" height="{bh}" rx="4" fill="{color}"/>')
            out.append(_t(bar_x + bar_w + 18, by + 12, f"{_pct(value)}  {who}", 16,
                          color if who != "Hold" else TEXT2, 600))
        out.append(f'<line x1="{zero:.1f}" x2="{zero:.1f}" y1="{y + 4}" y2="{y + 72}" stroke="{LINE}" stroke-width="2"/>')
        if i:
            out.append(f'<line x1="64" x2="{W - 64}" y1="{y}" y2="{y}" stroke="{LINE}"/>')
    if not periods:
        out.append(_t(64, top + 40, "The long replays are still running.", 26, TEXT2))

    stamp = rb.get("computed_at") or state.get("status", {}).get("last_update")
    when = datetime.fromisoformat(stamp.replace("Z", "+00:00")).strftime("%d %b %Y") if stamp else ""
    legend_y = H - 34
    out.append(f'<rect x="64" y="{legend_y - 13}" width="14" height="14" rx="3" fill="{UP}"/>')
    out.append(_t(86, legend_y, "beat holding", 17, TEXT2))
    out.append(f'<rect x="206" y="{legend_y - 13}" width="14" height="14" rx="3" fill="{DOWN}"/>')
    out.append(_t(228, legend_y, "behind", 17, TEXT2))
    out.append(_t(W - 64, legend_y, f"Paper money, not advice \u00b7 {when} \u00b7 {REPO}", 17, TEXT2, anchor="end"))
    out.append("</svg>")
    return "".join(out)

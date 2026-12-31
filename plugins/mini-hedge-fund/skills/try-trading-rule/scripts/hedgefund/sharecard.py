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
# the dashboard's light sheet: a deep teal band, white page, hairlines; green and red for gain and loss only
PAGE, BAND, LINE, RULE = "#ffffff", "#0f4b4f", "#dbe2e2", "#a9b5b6"
TEXT, TEXT2 = "#13201f", "#4c5a5b"
UP, DOWN, HOLD = "#0b7544", "#b3322b", "#7b888c"
FONT = "Barlow, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif"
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
           f'font-family="{FONT}">', f'<rect width="{W}" height="{H}" fill="{PAGE}"/>',
           f'<rect width="{W}" height="64" fill="{BAND}"/>']
    out.append(_t(64, 41, "Mini Hedge Fund", 24, "#ffffff", 600))
    out.append(_t(W - 64, 41, "DEMO PRICES" if demo else "Long replay", 20, "#ffd07a" if demo else "#c3dbda", 600, "end"))
    out.append(_t(64, 124, headline(rb), 40, TEXT, 600))
    subtitle = "Same rules, fees and slippage, replayed on " + ("made-up" if demo else "real Kraken") + " prices"
    out.append(_t(64, 160, subtitle, 22, TEXT2))

    # one row per period: label, then a bar for buy-and-hold and each robot on one shared scale from zero
    top, row_h, label_w = 200, 90, 210
    bar_x, bar_w = 64 + label_w, 520
    values = [abs(p["benchmark_return_pct"]) for p in periods]
    values += [abs(s["return_pct"]) for p in periods for s in p["strategies"]]
    reach = max(values + [1.0])
    zero = bar_x + bar_w / 2
    out.append(f'<line x1="64" x2="{W - 64}" y1="{top}" y2="{top}" stroke="{RULE}" stroke-width="2"/>')
    for i, period in enumerate(periods[:4]):
        y = top + i * row_h
        out.append(_t(64, y + 41, period["span"], 26, TEXT, 600))
        out.append(_t(64, y + 66, CANDLES.get(period["timeframe"], period["timeframe"]), 18, TEXT2))
        rows = [("Hold", period["benchmark_return_pct"], HOLD)]
        for sid in strategies:
            row = next((s for s in period["strategies"] if s["id"] == sid), None)
            if row:
                verdict = "beat holding" if row["beat_hold"] else "behind"
                rows.append((f"{names.get(sid, sid)}, {verdict}", row["return_pct"], UP if row["beat_hold"] else DOWN))
        step = min(25.0, (row_h - 12) / len(rows))
        bh = step * 0.55
        for j, (who, value, color) in enumerate(rows):
            by = y + row_h / 2 + (j - len(rows) / 2) * step + (step - bh) / 2
            width = max(1.0, abs(value) / reach * (bar_w / 2))
            x = zero if value >= 0 else zero - width
            out.append(f'<rect x="{x:.1f}" y="{by:.1f}" width="{width:.1f}" height="{bh:.1f}" fill="{color}"/>')
            out.append(_t(bar_x + bar_w + 24, round(by + bh / 2 + 6, 1), f"{_pct(value)}  {who}", min(18, round(step * 0.8)),
                          color if who != "Hold" else TEXT, 600))
        out.append(f'<line x1="{zero:.1f}" x2="{zero:.1f}" y1="{y + 6}" y2="{y + row_h - 6}" stroke="{TEXT2}" stroke-width="1.5"/>')
        out.append(f'<line x1="64" x2="{W - 64}" y1="{y + row_h}" y2="{y + row_h}" stroke="{LINE}"/>')
    if not periods:
        out.append(_t(64, top + 52, "The long replays are still running.", 26, TEXT2))

    stamp = rb.get("computed_at") or state.get("status", {}).get("last_update")
    when = datetime.fromisoformat(stamp.replace("Z", "+00:00")).strftime("%d %b %Y") if stamp else ""
    out.append(_t(64, H - 24, "Bars start at 0%.", 17, TEXT2))
    out.append(_t(W - 64, H - 24, f"Paper money, not advice \u00b7 {when} \u00b7 {REPO}", 17, TEXT2, anchor="end"))
    out.append("</svg>")
    return "".join(out)

"""``--export DIR``: write the dashboard as static files, for a public track record.

The folder can be served by any static host (GitHub Pages, for example): ``index.html`` reads
``state.json`` beside it instead of the live API, and shows that it is a published record.
Also written: ``trades.csv`` (every trade), ``badge.svg`` (the headline for a README) and
``summary.json`` (the headline numbers) and ``share-card.svg`` (the long replays as a picture). Nothing in the folder can change the fund.
"""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from xml.sax.saxutils import escape

from .server import STATIC_DIR, to_json, trades_to_csv
from .sharecard import share_card_svg

BADGE_LABEL = "robots vs buy-and-hold"


def headline(state: dict, now: float | None = None) -> dict:
    """The live result in numbers: days running, fund and buy-and-hold returns, and the gap in points."""
    from datetime import datetime

    account = state["account"]
    now = time.time() if now is None else now
    inception = account.get("inception")
    days = 0.0
    if inception:
        started = datetime.fromisoformat(inception.replace("Z", "+00:00")).timestamp()
        days = max(0.0, (now - started) / 86_400)
    fund, hold = account["return_pct"], account["benchmark_return_pct"]
    return {
        "days": round(days, 1),
        "fund_return_pct": fund,
        "benchmark_return_pct": hold,
        "gap_points": round(fund - hold, 2),
        "equity": account["equity"],
        "trades": sum(s.get("trades", 0) for s in state.get("strategies", [])),
        "updated": state["status"].get("last_update"),
        "mode": state["mode"],
        "long_replay_verdict": (state.get("robustness") or {}).get("verdict"),
    }


def badge_svg(summary: dict) -> str:
    """A shields-style badge: 'robots vs buy-and-hold | +1.2 pts, day 12'."""
    gap, days = summary["gap_points"], summary["days"]
    day_text = f"day {int(days) + 1}"
    value = f"{gap:+.1f} pts, {day_text}" if days >= 1 else f"too early, {day_text}"
    if summary["mode"] == "demo":
        value += " (demo)"
    color = "#2ea44f" if gap > 0 and days >= 1 else "#cb2431" if gap < 0 and days >= 1 else "#6a737d"
    left_w, right_w = 7 * len(BADGE_LABEL) + 12, 7 * len(value) + 12
    width = left_w + right_w
    label, text = escape(BADGE_LABEL), escape(value)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="20" role="img" '
        f'aria-label="{label}: {text}"><title>{label}: {text}</title>'
        f'<rect width="{left_w}" height="20" fill="#555"/><rect x="{left_w}" width="{right_w}" height="20" fill="{color}"/>'
        f'<g fill="#fff" font-family="Verdana,DejaVu Sans,sans-serif" font-size="11" text-anchor="middle">'
        f'<text x="{left_w / 2:.1f}" y="14">{label}</text><text x="{left_w + right_w / 2:.1f}" y="14">{text}</text></g></svg>'
    )


def export_site(state: dict, trades: list[dict], out_dir: Path, now: float | None = None) -> list[Path]:
    """Write the static record into ``out_dir`` (created if missing). Returns the files written."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    # the page asks for static/app.js and friends, as the local server serves them
    shutil.copytree(STATIC_DIR, out_dir / "static", dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("index.html", "README.md"))
    page = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    page = page.replace('<html lang="en">', '<html lang="en" data-static="1">', 1)
    (out_dir / "index.html").write_text(page, encoding="utf-8")
    published = dict(state)
    published["status"] = dict(state["status"], next_update=None)  # the next run is the scheduler's business
    summary = headline(state, now)
    written = {
        "state.json": to_json(published),
        "trades.csv": trades_to_csv(trades),
        "summary.json": json.dumps(summary, indent=2).encode("utf-8"),
        "badge.svg": badge_svg(summary).encode("utf-8"),
        "share-card.svg": share_card_svg(state).encode("utf-8"),
    }
    for name, body in written.items():
        (out_dir / name).write_bytes(body)
    (out_dir / ".nojekyll").write_bytes(b"")  # serve vendor/ and assets/ as they are
    return [out_dir / name for name in ["index.html", *written]]

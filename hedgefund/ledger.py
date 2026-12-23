"""A day-by-day record of the paper fund that is hard to rewrite quietly.

One JSON line per UTC day: the trades of that day, the fund's value and the fingerprint (SHA-256)
of the line before. Changing one old trade changes that day's fingerprint, so every later line
stops matching and ``python fund.py --verify`` names the first day that no longer fits.

What this does not prove: whoever holds the file can rebuild every line from scratch. What an
outsider can check is when each line first appeared: the public track record adds it to the
branch ``track-record-ledger`` as an ordinary commit, never a forced push, so GitHub shows the
date every day was first published.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

LEDGER_FILE = "ledger.jsonl"
GENESIS = "0" * 64  # the "line before" of the first line
VERSION = 1


def day_of(iso_time: str) -> str:
    return iso_time[:10]


def today(now: float) -> str:
    return datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d")


def fingerprint(entry: dict) -> str:
    """SHA-256 of the line without its own fingerprint, keys sorted, no spaces."""
    body = {key: value for key, value in entry.items() if key != "hash"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def read(path: Path) -> list[dict]:
    path = Path(path)
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def write(path: Path, entries: list[dict]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps(entry, sort_keys=True, separators=(",", ":")) + "\n" for entry in entries)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def update(path: Path, state: dict, trades: list[dict], now: float) -> dict:
    """Add or refresh today's line. Lines of earlier days are never changed.

    ``trades`` is every trade of the fund (any order). The first line also carries every trade made
    before the record started, so nothing is left out. Returns today's line."""
    entries = read(path)
    day = today(now)
    if entries and entries[-1]["day"] > day:
        raise ValueError(f"the record already has {entries[-1]['day']}, which is after today ({day})")
    if entries and entries[-1]["day"] == day:
        entries.pop()  # today is still open: its line is rebuilt until the day is over
    recorded = {trade["id"] for entry in entries for trade in entry["trades"]}
    new = sorted((t for t in trades if t["id"] not in recorded and day_of(t["time"]) <= day),
                 key=lambda t: (t["time"], t["id"]))
    account = state.get("account", {})
    entry = {
        "v": VERSION,
        "day": day,
        "updated": datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "value": round(float(account.get("equity", 0.0)), 2),
        "return_pct": account.get("return_pct"),
        "benchmark_return_pct": account.get("benchmark_return_pct"),
        "trades": new,
        "prev": entries[-1]["hash"] if entries else GENESIS,
    }
    entry["hash"] = fingerprint(entry)
    write(path, entries + [entry])
    return entry


def check(entries: list[dict], trades: list[dict] | None = None) -> list[str]:
    """Problems with the record, oldest first; an empty list means it holds together.

    With ``trades`` (the fund's own trades), also check that every recorded trade is still in the
    fund exactly as written, and that no trade of a finished day is missing from the record."""
    problems: list[str] = []
    prev, last_day = GENESIS, ""
    for number, entry in enumerate(entries, 1):
        day = entry.get("day", f"line {number}")
        if entry.get("prev") != prev:
            problems.append(f"{day}: does not follow the day before it (a line was changed, added or removed)")
            break
        if fingerprint(entry) != entry.get("hash"):
            problems.append(f"{day}: its contents were changed after it was written")
            break
        if day <= last_day:
            problems.append(f"{day}: comes after {last_day}, out of order")
            break
        prev, last_day = entry["hash"], day
    if problems or trades is None:
        return problems
    recorded = {t["id"]: (entry["day"], t) for entry in entries for t in entry["trades"]}
    fund = {t["id"]: t for t in trades}
    for trade_id, (day, written) in sorted(recorded.items(), key=lambda item: item[1][0]):
        if trade_id not in fund:
            problems.append(f"{day}: trade {trade_id} is in the record but no longer in the fund")
        elif fund[trade_id] != written:
            problems.append(f"{day}: trade {trade_id} in the fund no longer matches the record")
    for trade in sorted(fund.values(), key=lambda t: t["time"]):
        if trade["id"] not in recorded and day_of(trade["time"]) < last_day:
            problems.append(f"{day_of(trade['time'])}: trade {trade['id']} is in the fund but missing from the record")
    return problems

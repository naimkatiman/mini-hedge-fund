"""SQLite persistence: round trip, snapshot thinning, candle cache, wipe and schema guard."""

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from support import make_candles

from hedgefund.portfolio import Portfolio
from hedgefund.store import SCHEMA_VERSION, FundLock, FundLockedError, Store, StoreError, thin_snapshots

DAY = 86_400


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "nested" / "fund.db"
        self.store = Store(self.path)

    def tearDown(self):
        self.tmp.cleanup()  # also proves no connection keeps the file locked

    def save_example_fund(self):
        portfolio = Portfolio(10_000, ["trend", "meanrev"], ["BTC", "GOLD"])
        first = [portfolio.buy("trend", "BTC", 100.0, 10, "in"), portfolio.sell("trend", "BTC", 110.0, 20, "out")]
        second = [portfolio.buy("meanrev", "GOLD", 3600.0, 30, "dip")]
        portfolio.position("meanrev", "GOLD").high_since_entry = 3650.0
        common = dict(inception=5.0, symbols=["BTC", "GOLD"], portfolio=portfolio,
                      benchmark_entries={"BTC": 100.0, "GOLD": 3600.0})
        self.store.save(**common, last_candles={("trend", "BTC"): 900}, new_trades=first,
                        snapshot=(20.0, 10_010.0, 10_005.0), events=[(20.0, "info", "first")])
        self.store.save(**common, last_candles={("trend", "BTC"): 1800, ("meanrev", "GOLD"): 1800},
                        new_trades=second, snapshot=(30.0, 10_020.0, 10_001.0), events=[(30.0, "info", "second")],
                        mode="demo", last_prices={"GOLD": (3610.0, 29.0)})
        return portfolio

    def test_round_trip(self):
        self.assertIsNone(self.store.load_fund())
        self.assertFalse(self.store.has_fund())
        portfolio = self.save_example_fund()
        record = Store(self.path).load_fund()
        self.assertEqual(record.inception, 5.0)
        self.assertEqual(record.symbols, ["BTC", "GOLD"])
        self.assertEqual(record.benchmark_entries, {"BTC": 100.0, "GOLD": 3600.0})
        self.assertEqual(record.last_candles, {("trend", "BTC"): 1800, ("meanrev", "GOLD"): 1800})
        self.assertEqual(record.snapshots, [(20.0, 10_010.0, 10_005.0), (30.0, 10_020.0, 10_001.0)])
        self.assertEqual([e[2] for e in record.events], ["first", "second"])
        loaded = record.portfolio
        self.assertEqual([t.to_dict() for t in loaded.trades], [t.to_dict() for t in portfolio.trades])
        self.assertEqual(loaded.positions, portfolio.positions)
        self.assertEqual(loaded.position("meanrev", "GOLD").high_since_entry, 3650.0)
        self.assertEqual(loaded.sleeves, portfolio.sleeves)
        self.assertEqual(loaded.next_trade_id, 4)
        self.assertEqual(len(self.store.all_trades()), 3)
        self.assertEqual(record.mode, "demo")
        self.assertEqual(record.last_prices, {"GOLD": (3610.0, 29.0)})

    def test_wipe_keeps_candles(self):
        self.save_example_fund()
        self.store.save_candles("BTC", make_candles([1.0, 2.0, 3.0]))
        self.store.wipe_fund()
        self.assertIsNone(self.store.load_fund())
        self.assertEqual(len(self.store.load_candles("BTC", 10)), 3)

    def test_candle_cache(self):
        candles = make_candles([float(i) for i in range(1, 11)])
        self.store.save_candles("ETH", candles[:6])
        self.store.save_candles("ETH", candles[4:])  # overlapping rows are replaced, not duplicated
        self.assertEqual(self.store.load_candles("ETH", 100), candles)
        self.assertEqual(self.store.load_candles("ETH", 3), candles[-3:])
        self.store.prune_candles(candles[5].t)
        self.assertEqual(self.store.load_candles("ETH", 100), candles[5:])

    def test_newer_schema_is_refused(self):
        with sqlite3.connect(self.path) as conn:
            conn.execute("UPDATE meta SET value = ? WHERE key = 'schema_version'", (json.dumps(SCHEMA_VERSION + 1),))
            conn.execute("INSERT OR IGNORE INTO meta VALUES ('schema_version', ?)", (json.dumps(SCHEMA_VERSION + 1),))
        conn.close()
        with self.assertRaises(StoreError):
            Store(self.path)

    def test_a_damaged_file_says_how_to_start_again(self):
        """Regression: a damaged fund.db ended the run with a raw sqlite3 traceback."""
        self.path.write_bytes(b"not a database " * 200)
        with self.assertRaises(StoreError) as caught:
            Store(self.path)
        self.assertIn("--reset", str(caught.exception))
        self.assertIn(str(self.path), str(caught.exception))

    def test_delete_files(self):
        self.save_example_fund()
        self.assertTrue(Store.delete_files(self.path))
        self.assertFalse(self.path.exists())
        self.assertFalse(Store.delete_files(self.path))

    def test_lock_allows_one_holder_per_data_dir(self):
        """Regression: a second instance on the same data dir traded the same fund and overwrote trades."""
        first, second = FundLock(self.tmp.name), FundLock(self.tmp.name)
        first.acquire()
        first.note("http://127.0.0.1:8765")
        try:
            with self.assertRaisesRegex(FundLockedError, r"already running \(dashboard at http://127\.0\.0\.1:8765\)"):
                second.acquire()
        finally:
            first.release()
        second.acquire()  # free again once released
        second.release()

    def test_snapshots_thinned_after_seven_days_in_db_and_memory(self):
        hourly = [(float(t), 1_000.0, 1_000.0) for t in range(0, 10 * DAY, 3600)]
        recent = [(9 * DAY + 60.0 * i, 1_000.0, 1_000.0) for i in range(20)]  # every minute
        old_burst = [(DAY + 60.0 * i, 1_000.0, 1_000.0) for i in range(20)]  # every minute, long ago
        series = sorted(hourly + recent + old_burst)
        with sqlite3.connect(self.path) as conn:
            conn.executemany("INSERT INTO snapshots VALUES (?, ?, ?)", series[:-1])
        conn.close()
        self.store.save(inception=0.0, symbols=["BTC"], portfolio=Portfolio(1_000, ["trend"], ["BTC"]),
                        benchmark_entries={}, last_candles={}, snapshot=series[-1])
        thinned = thin_snapshots(series, now=series[-1][0])
        self.assertEqual(self.store.load_fund().snapshots, thinned)
        old = [p for p in thinned if p[0] < series[-1][0] - 7 * DAY]
        self.assertEqual(len({int(p[0] // 300) for p in old}), len(old))  # at most 1 per 5 minutes
        self.assertLess(len(old), len([p for p in series if p[0] < series[-1][0] - 7 * DAY]))
        self.assertTrue(all(p in thinned for p in recent))

if __name__ == "__main__":
    unittest.main()

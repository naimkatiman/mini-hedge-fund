#!/usr/bin/env python3
"""Mini Hedge Fund: would a simple trading strategy beat buy-and-hold on today's market?

Run ``python fund.py`` for the live paper fund and dashboard, ``--demo`` for offline synthetic
prices, or ``--once`` for one poll and a printed summary. ``--help`` lists every option.
The code lives in the ``hedgefund`` package; this file only starts it.
"""

import sys

if sys.version_info < (3, 10):
    sys.exit("Mini Hedge Fund needs Python 3.10 or newer (you have %d.%d)." % sys.version_info[:2])

from hedgefund.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main(prog="fund.py"))

#!/bin/sh
# Double-click to start Mini Hedge Fund on a Mac (paper money only). The first time, macOS may ask
# you to confirm: right-click this file, choose Open, then Open again.
cd "$(dirname "$0")" || exit 1
if command -v python3 >/dev/null 2>&1; then
  python3 fund.py --serve "$@"
else
  echo "Mini Hedge Fund needs Python 3.10 or newer."
  echo "Install it from https://www.python.org/downloads/ and then double-click this file again."
fi
echo
printf "Press Enter to close this window. "
read -r _

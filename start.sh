#!/bin/sh
# Start Mini Hedge Fund on Linux (paper money only): ./start.sh, or double-click it in your file manager.
# Options can follow, for example ./start.sh --demo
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

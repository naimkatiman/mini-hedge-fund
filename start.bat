@echo off
rem Double-click to start Mini Hedge Fund (paper money only). Extra options can follow, e.g. start.bat --demo
cd /d "%~dp0"
where py >nul 2>nul && (py -3 fund.py --serve %* & goto done)
where python >nul 2>nul && (python fund.py --serve %* & goto done)
echo Mini Hedge Fund needs Python 3.10 or newer.
echo Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH", then double-click this file again.
:done
echo.
pause

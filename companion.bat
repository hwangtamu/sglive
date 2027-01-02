@echo off
rem Starts the co-pilot for Path of Exile on Windows. A double-click is enough.
rem   companion.bat          starts it; close its window to stop it
rem   companion.bat check    tries out everything it needs, best with the game open
rem   companion.bat profile  summarizes recent map clears
rem   companion.bat report   shows the maps of the last session
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONUTF8=1
if not exist .venv\Scripts\python.exe (
  echo Preparing Python for the first start. This takes some minutes...
  where uv >nul 2>nul && (
    uv venv --python 3.12 .venv && uv pip install -r companion\requirements-windows.txt
  ) || (
    py -3.12 -m venv .venv && .venv\Scripts\python -m pip install -r companion\requirements-windows.txt
  )
)
rem What only this computer needs, such as the address of a model that runs on it, is in a file of its own.
set CONFIG=sglive.yaml
if exist sglive.local.yaml set CONFIG=sglive.local.yaml
if /i "%~1"=="profile" (
  .venv\Scripts\python -m companion.profiling
  exit /b
)
.venv\Scripts\python -m companion %* --config %CONFIG%
pause

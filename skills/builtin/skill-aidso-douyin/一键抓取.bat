@echo off
chcp 65001 >nul
REM AIDSO Douyin low-follower hot list - one-click fetch (double-click to run)
REM Optional arg: number of rows, e.g.  run 300
pushd "%~dp0..\..\.."
if not exist ".venv\Scripts\python.exe" (
  echo [ERROR] EASEL .venv python not found. Run this from inside the EASEL workspace.
  echo.
  pause
  popd
  exit /b 1
)
echo Fetching AIDSO Douyin low-follower hot list ...
echo.
".venv\Scripts\python.exe" skills\builtin\skill-aidso-douyin\scripts\run.py %*
echo.
echo Done. Data is in the output folder shown above.
pause
popd

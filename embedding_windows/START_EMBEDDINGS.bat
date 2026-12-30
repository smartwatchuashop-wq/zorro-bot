@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
set PYTHONUTF8=1
if not exist ".venv\Scripts\python.exe" (
  py -3 -m venv .venv
  if errorlevel 1 goto end
)
if not exist ".venv\install.ok" (
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 goto end
  echo OK>".venv\install.ok"
)
:menu
echo.
echo 1 - Setup (once)
echo 2 - Status (no Gemini calls)
echo 3 - Test 5 products
echo 4 - Index up to 200 remaining products
echo 5 - Index all current products (up to 1200)
echo 0 - Exit
set "choice="
set /p "choice=Choose: "
if "%choice%"=="1" ".venv\Scripts\python.exe" index_embeddings_v8.py setup
if "%choice%"=="2" ".venv\Scripts\python.exe" index_embeddings_v8.py status
if "%choice%"=="3" ".venv\Scripts\python.exe" index_embeddings_v8.py test
if "%choice%"=="4" ".venv\Scripts\python.exe" index_embeddings_v8.py index --limit 200
if "%choice%"=="5" ".venv\Scripts\python.exe" index_embeddings_v8.py index --limit 1200
if "%choice%"=="0" exit /b 0
goto menu
:end
echo Setup failed. Python 3.11+ and Internet are required.
pause

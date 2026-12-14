@echo off
setlocal
REM Jalankan harian: baca PO baru di folder inbox\, lalu kirim pengingat yang jatuh tempo.
REM Rahasia opsional di file .env (baris: NAMA=nilai)
cd /d "%~dp0"
if not exist inbox mkdir inbox
if not exist logs mkdir logs
if not exist arsip mkdir arsip
if exist .env for /f "usebackq eol=# tokens=1* delims==" %%a in (".env") do set "%%a=%%b"

REM Pakai virtualenv kalau ada, kalau tidak python di PATH.
set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"

echo === %date% %time% run_daily === >> logs\run_daily.log
REM Tanpa argumen: folder dibaca dari [inbox] dirs di config.toml
"%PY%" -m po_reminder ingest --archive arsip >> logs\run_daily.log 2>&1
set ING=%errorlevel%
"%PY%" -m po_reminder generate-settlements >> logs\run_daily.log 2>&1
set SETL=%errorlevel%
"%PY%" -m po_reminder remind --send >> logs\run_daily.log 2>&1
set REM=%errorlevel%
echo ingest exit=%ING% settlements exit=%SETL% remind exit=%REM% >> logs\run_daily.log
if not "%ING%%SETL%%REM%"=="000" exit /b 1
exit /b 0

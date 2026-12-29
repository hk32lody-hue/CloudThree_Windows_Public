@echo off
setlocal
title Cloud Three Offline Tests
if not exist "%~dp0test_ui.py" exit /b 2
if exist "%LocalAppData%\Programs\Python\Python313\python.exe" goto installed
where.exe py.exe >nul 2>nul
if errorlevel 1 goto fallback
py.exe -3.13 -I -S -V >nul 2>nul
if errorlevel 1 goto fallback
py.exe -3.13 -B -I -S -X utf8 "%~dp0check.py"
goto finished
:installed
"%LocalAppData%\Programs\Python\Python313\python.exe" -B -I -S -X utf8 "%~dp0check.py"
goto finished
:fallback
python.exe -B -I -S -X utf8 "%~dp0check.py"
:finished
set "TEST_RESULT=%ERRORLEVEL%"
if /I not "%~1"=="--ci" pause
exit /b %TEST_RESULT%

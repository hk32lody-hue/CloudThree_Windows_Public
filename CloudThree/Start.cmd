@echo off
setlocal
title Cloud Three
if not exist "%~dp0main.py" goto unpack
if exist "%LocalAppData%\Programs\Python\Python313\python.exe" goto installed
where.exe py.exe >nul 2>nul
if errorlevel 1 goto fallback
py.exe -3.13 -I -S -V >nul 2>nul
if errorlevel 1 goto fallback
py.exe -3.13 -B -I -S -X utf8 "%~dp0main.py"
goto finished
:installed
"%LocalAppData%\Programs\Python\Python313\python.exe" -B -I -S -X utf8 "%~dp0main.py"
goto finished
:fallback
python.exe -B -I -S -X utf8 "%~dp0main.py"
:finished
if not errorlevel 1 exit /b 0
echo Startup failed. Requires Windows x64, Python 3.13 x64 and Tk.
pause
exit /b 1
:unpack
echo Extract the complete ZIP before opening Start.cmd.
pause
exit /b 1

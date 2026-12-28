@echo off
rem Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
setlocal
rem Windows' Python manager would download a Python when `py -3` finds none. The search goes on instead.
set "PYTHON_MANAGER_AUTOMATIC_INSTALL=false"
rem Needs Python 3.10 or newer: the py launcher, then python.exe, then uv, which brings its own.
for %%P in (py.exe) do set "FOUND=%%~$PATH:P"
if not defined FOUND goto python
rem Only discovery may fall through. A failed command may already have delivered input.
"%FOUND%" -3 -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>nul || goto python
"%FOUND%" -3 "%~dp0cli\pw.py" %*
exit /b %errorlevel%

:python
rem Ask each python.exe first: Windows ships a stub of that name that only opens the Microsoft Store.
for %%D in ("%PATH:;=" "%") do if exist "%%~D\python.exe" (
    "%%~D\python.exe" -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>nul && set "FOUND=%%~D\python.exe" && goto run
)
for %%P in (uv.exe) do set "FOUND=%%~$PATH:P"
if not defined FOUND goto missing
"%FOUND%" run --quiet --no-project --python ">=3.10" "%~dp0cli\pw.py" %*
exit /b %errorlevel%

:run
"%FOUND%" "%~dp0cli\pw.py" %*
exit /b %errorlevel%

:missing
>&2 echo {"status":"refused","reason":"python_missing","message":"PawnWire needs Python 3.10 or newer, or uv, and found neither on PATH. Install one, open a new terminal and try again."}
exit /b 9009

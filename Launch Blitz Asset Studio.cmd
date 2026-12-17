@echo off
setlocal
pushd "%~dp0" || exit /b 1

set "blitz_python=%APPDATA%\uv\python\cpython-3.13-windows-x86_64-none\python.exe"
if exist "%blitz_python%" goto :python_found
set "blitz_python="
for /f "delims=" %%P in ('py.exe -3.13 -c "import sys; print(sys.executable)" 2^>nul') do set "blitz_python=%%P"
if defined blitz_python goto :python_found
for /f "delims=" %%P in ('where.exe python.exe 2^>nul') do if not defined blitz_python set "blitz_python=%%P"
if not defined blitz_python goto :missing_python

:python_found
"%blitz_python%" -c "import sys, tkinter; sys.exit(0 if sys.version_info[:2] >= (3, 13) else 1)" >nul 2>&1
if errorlevel 1 goto :missing_python
if /i "%~1"=="--check" (
    echo Python and Tkinter are available.
    "%blitz_python%" -c "import blitz_asset_studio.desktop; print('Blitz Asset Studio is available.')"
    if errorlevel 1 goto :failed
    popd
    exit /b 0
)

for %%P in ("%blitz_python%") do set "blitz_pythonw=%%~dpPpythonw.exe"
if not exist "%blitz_pythonw%" set "blitz_pythonw=%blitz_python%"
start "" "%blitz_pythonw%" "%~dp0Launch Blitz Asset Studio.pyw"
if errorlevel 1 goto :failed
popd
exit /b 0

:missing_python
echo Blitz Asset Studio requires Python 3.13 or newer with Tkinter.
goto :failed

:failed
popd
if /i not "%~1"=="--check" pause
exit /b 1

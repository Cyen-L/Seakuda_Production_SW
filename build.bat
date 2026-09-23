@echo off
setlocal

rem ---------------------------------------------------------------------------
rem Build "Seakuda Battery Sorter - YYMMDD" and stage a ready-to-run release.
rem ---------------------------------------------------------------------------

rem Always build from this script's folder so every relative path below resolves.
cd /d "%~dp0"

rem The project virtual environment is the interpreter that has the packaging
rem dependencies; the plain "python" on PATH does not have PyInstaller.
set "PYTHON=python"
if exist "env\Scripts\python.exe" set "PYTHON=env\Scripts\python.exe"

rem Build name carries the build date so each release keeps its own folder.
for /f "delims=" %%i in ('powershell -NoProfile -Command "Get-Date -Format yyMMdd"') do set "DATESTAMP=%%i"
if "%DATESTAMP%"=="" (
    echo Could not determine the build date. Exiting.
    pause
    exit /b 1
)
set "APPNAME=Seakuda Battery Sorter - %DATESTAMP%"
set "RELEASE_DIR=release\%APPNAME%"

echo Packaging "%APPNAME%" with PyInstaller...
"%PYTHON%" -m PyInstaller --name "%APPNAME%" --onedir --windowed --noconfirm main.py
if errorlevel 1 (
    echo PyInstaller failed. Exiting.
    pause
    exit /b 1
)

rem Move the packaged application out of dist into release\.
if not exist "release" mkdir "release"
if exist "%RELEASE_DIR%" (
    echo Removing the previous "%RELEASE_DIR%"...
    rmdir /s /q "%RELEASE_DIR%"
)
echo Moving "dist\%APPNAME%" to "%RELEASE_DIR%"...
move "dist\%APPNAME%" "%RELEASE_DIR%"
if errorlevel 1 (
    echo Could not move the packaged application. Exiting.
    pause
    exit /b 1
)

rem Ship the runtime files the application requires next to the executable.
echo Copying config.ini and data\ into "%RELEASE_DIR%"...
copy /y "config.ini" "%RELEASE_DIR%\config.ini" >nul
if errorlevel 1 (
    echo Could not copy config.ini. Exiting.
    pause
    exit /b 1
)
xcopy "data" "%RELEASE_DIR%\data\" /e /i /y /q
if errorlevel 1 (
    echo Could not copy the data folder. Exiting.
    pause
    exit /b 1
)

rem Remove the intermediate build folders and the generated spec file. Antivirus and
rem the search indexer hold handles on the freshly written binaries for a moment, so
rem the first delete can fail; retry with a short wait before reporting a leftover.
echo Cleaning dist, build and "%APPNAME%.spec"...
for %%d in ("dist" "build") do for /l %%n in (1,1,5) do if exist %%d (
    rmdir /s /q %%d 2>nul
    if exist %%d ping -n 3 127.0.0.1 >nul
)
for %%d in ("dist" "build") do if exist %%d echo WARNING: could not delete %%d - please remove it manually.
if exist "%APPNAME%.spec" del /q "%APPNAME%.spec"

echo.
echo Release ready: %RELEASE_DIR%
pause

@echo off
setlocal

rem ---------------------------------------------------------------------------
rem Build "Seakuda Production DB Manager - YYMMDD" and stage a ready-to-run release.
rem ---------------------------------------------------------------------------

rem Always build from this script's folder so every relative path below resolves.
cd /d "%~dp0"

rem The project virtual environment is the interpreter that has the packaging
rem dependencies; the plain "python" on PATH does not have PyInstaller.
set "PYTHON=python"
if exist "env\Scripts\python.exe" set "PYTHON=env\Scripts\python.exe"

rem Say so up front when the chosen interpreter cannot package, instead of stopping
rem halfway with PyInstaller's own module-not-found traceback.
"%PYTHON%" -c "import PyInstaller" 2>nul
if errorlevel 1 (
    echo ERROR: PyInstaller is not installed for "%PYTHON%".
    echo        Install it into the project environment first:
    echo            "%PYTHON%" -m pip install pyinstaller
    pause
    exit /b 1
)

rem Build name carries the build date so each release keeps its own folder.
for /f "delims=" %%i in ('powershell -NoProfile -Command "Get-Date -Format yyMMdd"') do set "DATESTAMP=%%i"
if "%DATESTAMP%"=="" (
    echo Could not determine the build date. Exiting.
    pause
    exit /b 1
)
set "APPNAME=Seakuda Production DB Manager - %DATESTAMP%"
set "RELEASE_DIR=release\%APPNAME%"

echo Packaging "%APPNAME%" with PyInstaller...
rem --paths points at the monorepo root so the shared\ package is bundled too.
"%PYTHON%" -m PyInstaller --name "%APPNAME%" --onedir --windowed --noconfirm --paths "%~dp0..\.." main.py
if errorlevel 1 (
    echo PyInstaller failed. Exiting.
    pause
    exit /b 1
)

rem Move the packaged application out of dist into release\. A same-named release from an
rem earlier build has to be gone first, and it cannot be deleted while the application
rem still runs from it or a shell / Explorer window sits inside it - so retry, then stop
rem with a clear message instead of letting the move fail with a bare "Access is denied".
if not exist "release" mkdir "release"
if exist "%RELEASE_DIR%" (
    echo Removing the previous "%RELEASE_DIR%"...
    for /l %%n in (1,1,5) do if exist "%RELEASE_DIR%" (
        rmdir /s /q "%RELEASE_DIR%" 2>nul
        if exist "%RELEASE_DIR%" ping -n 3 127.0.0.1 >nul
    )
)
if exist "%RELEASE_DIR%" (
    echo.
    echo ERROR: "%RELEASE_DIR%" could not be deleted.
    echo        Close the application if it is running, and close any Explorer window or
    echo        terminal open inside that folder, then run this script again.
    pause
    exit /b 1
)

echo Moving "dist\%APPNAME%" to "%RELEASE_DIR%"...
move "dist\%APPNAME%" "%RELEASE_DIR%"
if errorlevel 1 (
    echo.
    echo ERROR: could not move "dist\%APPNAME%" to "%RELEASE_DIR%".
    echo        A file in one of those folders is probably locked; close the application
    echo        and any Explorer window inside them, then run this script again.
    pause
    exit /b 1
)

rem Ship the runtime files the application requires next to the executable. paths.py
rem resolves config.ini and activity_log.csv from the executable's own folder, so a
rem build without config.ini cannot reach the database.
echo Copying config.ini into "%RELEASE_DIR%"...
copy /y "config.ini" "%RELEASE_DIR%\config.ini" >nul
if errorlevel 1 (
    echo Could not copy config.ini. Exiting.
    pause
    exit /b 1
)

rem Start the field log empty: keep the header line so LogTab recognises the file, but
rem drop the build machine's history. The project's own log is left untouched, and the
rem header is read from logger so it cannot drift out of sync with the code.
echo Resetting "%RELEASE_DIR%\activity_log.csv" to its header row...
"%PYTHON%" -c "import csv, sys; from logger import HEADERS; f = open(sys.argv[1], 'w', newline='', encoding='utf-8'); csv.writer(f).writerow(HEADERS); f.close()" "%RELEASE_DIR%\activity_log.csv"
if errorlevel 1 (
    echo Could not reset the activity log. Exiting.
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

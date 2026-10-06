@echo off
setlocal

rem ---------------------------------------------------------------------------
rem Build "Seakuda Welding Data Tool - YYMMDD" and stage a ready-to-run release.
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
set "APPNAME=Seakuda Welding Data Tool - %DATESTAMP%"
set "RELEASE_DIR=release\%APPNAME%"

rem The .xls exports are read by xlrd, but pandas looks it up by name at call time,
rem which PyInstaller's static analysis cannot follow. Without this hidden import the
rem packaged tool fails with "Missing optional dependency 'xlrd'" on the first file.
echo Packaging "%APPNAME%" with PyInstaller...
"%PYTHON%" -m PyInstaller --name "%APPNAME%" --onedir --windowed --noconfirm --hidden-import xlrd main.py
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

rem Ship the runtime files the application requires next to the executable. config.ini
rem holds the station's database connection and is edited in the field, so it has to
rem stay beside the exe - which is where main.py looks for it once frozen.
echo Copying config.ini and products\ into "%RELEASE_DIR%"...
copy /y "config.ini" "%RELEASE_DIR%\config.ini" >nul
if errorlevel 1 (
    echo Could not copy config.ini. Exiting.
    pause
    exit /b 1
)
xcopy "products" "%RELEASE_DIR%\products\" /e /i /y /q
if errorlevel 1 (
    echo Could not copy the products folder. Exiting.
    pause
    exit /b 1
)

rem Start with an empty scan folder so the operator can drop exports in straight
rem away. The welding machine creates its YYYY_MM_DD day folders in there, and the
rem archive and failed folders are created by the application when it needs them.
rem The build machine's own scan\ content is deliberately left behind: those are
rem test exports, not part of the release.
echo Creating an empty scan folder in "%RELEASE_DIR%"...
mkdir "%RELEASE_DIR%\scan" 2>nul
if not exist "%RELEASE_DIR%\scan" (
    echo Could not create the scan folder in "%RELEASE_DIR%". Exiting.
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

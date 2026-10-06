@echo off
setlocal

rem ---------------------------------------------------------------------------
rem Build "Seakuda Polarity Checker - YYMMDD" and stage a ready-to-run release.
rem ---------------------------------------------------------------------------

rem Always build from this script's folder so every relative path below resolves.
cd /d "%~dp0"

rem The project virtual environment is the interpreter that has the packaging
rem dependencies; the plain "python" on PATH may not have PyInstaller.
set "PYTHON=python"
if exist "env\Scripts\python.exe" set "PYTHON=env\Scripts\python.exe"

rem Build name carries the build date so each release keeps its own folder.
for /f "delims=" %%i in ('powershell -NoProfile -Command "Get-Date -Format yyMMdd"') do set "DATESTAMP=%%i"
if "%DATESTAMP%"=="" (
    echo Could not determine the build date. Exiting.
    pause
    exit /b 1
)
set "APPNAME=Seakuda Polarity Checker - %DATESTAMP%"
set "RELEASE_DIR=release\%APPNAME%"

echo Packaging "%APPNAME%" with PyInstaller...
rem --paths points at the monorepo root so the shared\ package is bundled too.
"%PYTHON%" -m PyInstaller --name "%APPNAME%" --onedir --windowed --noconfirm --paths "%~dp0..\.." main.py
if errorlevel 1 (
    echo PyInstaller failed. Exiting.
    pause
    exit /b 1
)

rem Move the packaged application out of dist into release\. A same-named release from
rem an earlier build has to be gone first, and it cannot be deleted while the application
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

rem Ship the files the application reads at run time. They live next to the executable
rem (see paths.py): config.ini and the detection models. The data\ folder the app uses
rem for its log, caches and offline queue is deliberately NOT copied - each machine
rem starts with an empty one.
echo Copying config.ini into "%RELEASE_DIR%"...
copy /y "config.ini" "%RELEASE_DIR%\config.ini" >nul
if errorlevel 1 (
    echo Could not copy config.ini. Exiting.
    pause
    exit /b 1
)

rem Ship the model folder that model_dir names in config.ini, so the release cannot
rem drift away from the configured location. A bare folder name is expected; an
rem absolute model_dir is not handled here.
set "MODEL_DIR="
for /f "tokens=1,* delims==" %%a in ('findstr /r /c:"^model_dir" "config.ini"') do set "MODEL_DIR=%%b"
for /f "tokens=*" %%a in ("%MODEL_DIR%") do set "MODEL_DIR=%%a"
if "%MODEL_DIR%"=="" (
    echo ERROR: could not read model_dir from config.ini. Exiting.
    pause
    exit /b 1
)

rem Without a model the application cannot detect anything, but that should not break
rem the build: warn and still produce the release.
if not exist "%MODEL_DIR%\*.pt" (
    echo WARNING: no .pt model found in "%MODEL_DIR%" - the release will not be able to detect anything.
) else (
    echo Copying "%MODEL_DIR%" into "%RELEASE_DIR%"...
    xcopy "%MODEL_DIR%" "%RELEASE_DIR%\%MODEL_DIR%\" /e /i /y /q
    if errorlevel 2 (
        echo Could not copy the model folder. Exiting.
        pause
        exit /b 1
    )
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

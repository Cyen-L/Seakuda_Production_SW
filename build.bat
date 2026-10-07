@echo off
setlocal

rem ===========================================================================
rem  Seakuda production line - build the workstation apps.
rem
rem    build.bat                 build all five apps
rem    build.bat main|bs|pc|wd|bc   build a single app
rem
rem  Each app is packaged from its own folder with the repository's env\ interpreter,
rem  so all five bundles carry the same library versions (see requirements.txt).
rem  The monorepo root is passed to PyInstaller via --paths so the shared\
rem  package is bundled. Releases land in release\<Name - YYMMDD>\ at the repo root.
rem ===========================================================================

rem Always run from the repository root so every relative path resolves.
cd /d "%~dp0"
set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"

set "WHICH=%~1"
if "%WHICH%"=="" set "WHICH=all"

rem Build name carries the build date so each release keeps its own folder.
for /f "delims=" %%i in ('powershell -NoProfile -Command "Get-Date -Format yyMMdd"') do set "DATESTAMP=%%i"
if "%DATESTAMP%"=="" (
    echo Could not determine the build date. Exiting.
    exit /b 1
)

if /i "%WHICH%"=="all" (
    call :build SkSB_Main "Seakuda Production DB Manager"
    call :build SkSB_BS   "Seakuda Battery Sorter"
    call :build SkSB_PC   "Seakuda Polarity Checker"
    call :build SkSB_WD   "Seakuda Welding Data Tool"
    call :build SkSB_BC   "Seakuda BC Assembly"
) else if /i "%WHICH%"=="main" (
    call :build SkSB_Main "Seakuda Production DB Manager"
) else if /i "%WHICH%"=="bs" (
    call :build SkSB_BS   "Seakuda Battery Sorter"
) else if /i "%WHICH%"=="pc" (
    call :build SkSB_PC   "Seakuda Polarity Checker"
) else if /i "%WHICH%"=="wd" (
    call :build SkSB_WD   "Seakuda Welding Data Tool"
) else if /i "%WHICH%"=="bc" (
    call :build SkSB_BC   "Seakuda BC Assembly"
) else (
    echo Unknown app "%WHICH%". Use: build.bat [main^|bs^|pc^|wd^|bc]
    exit /b 1
)

echo.
echo Done.
pause
exit /b 0


rem ===========================================================================
rem  :build <AppFolder> <PrettyName>
rem ===========================================================================
:build
setlocal
set "APP_DIR=%~1"
set "PRETTY=%~2"
set "APPNAME=%PRETTY% - %DATESTAMP%"
set "RELEASE_DIR=%ROOT%\release\%APPNAME%"

pushd "apps\%APP_DIR%"
if errorlevel 1 (
    echo Could not enter "apps\%APP_DIR%". Exiting.
    exit /b 1
)

rem One environment for the whole repository holds PyInstaller and every app's
rem libraries. The per-app env\ folders are gone: they had drifted into different
rem versions of the same packages, and SkSB_BC never had one, so it used to be built
rem with whatever "python" happened to be on PATH.
set "PYTHON=%ROOT%\env\Scripts\python.exe"
if not exist "%PYTHON%" (
    echo ERROR: no interpreter at "%PYTHON%".
    echo        Create it once with:
    echo            python -m venv env
    echo            env\Scripts\python -m pip install -r requirements.txt
    popd
    exit /b 1
)
"%PYTHON%" -c "import PyInstaller" 2>nul
if errorlevel 1 (
    echo ERROR: PyInstaller is not installed in "%PYTHON%".
    echo        Install it once with:
    echo            env\Scripts\python -m pip install -r requirements.txt
    popd
    exit /b 1
)

rem Only the welding tool needs an extra hidden import (pandas loads xlrd by name,
rem which PyInstaller's static analysis cannot follow).
set "EXTRA="
if /i "%APP_DIR%"=="SkSB_WD" set "EXTRA=--hidden-import xlrd"

echo.
echo ===== %APPNAME% =====
echo Packaging with PyInstaller...
"%PYTHON%" -m PyInstaller --name "%APPNAME%" --onedir --windowed --noconfirm --paths "%ROOT%" %EXTRA% main.py
if errorlevel 1 (
    echo PyInstaller failed for %APP_DIR%.
    popd
    exit /b 1
)

rem Replace the previous release in an order that cannot leave the station without one:
rem the old folder is renamed aside (a rename succeeds even while a shell or the app
rem itself sits inside it - only deleting is blocked), the new build takes its place,
rem and the old one is deleted afterwards. Deleting first - what this used to do - meant
rem that a locked folder left neither the old release nor the new one, which is exactly
rem what happened when the app under test was still running.
if not exist "%ROOT%\release" mkdir "%ROOT%\release"
if exist "%RELEASE_DIR%" (
    echo Moving the previous release aside...
    rmdir /s /q "%RELEASE_DIR%.old" 2>nul
    move "%RELEASE_DIR%" "%RELEASE_DIR%.old" >nul 2>&1
)
if exist "%RELEASE_DIR%" (
    echo ERROR: "%RELEASE_DIR%" could not be moved aside - close the app and any Explorer/terminal open inside it, then retry.
    popd
    exit /b 1
)

echo Moving "dist\%APPNAME%" to "%RELEASE_DIR%"...
move "dist\%APPNAME%" "%RELEASE_DIR%"
if errorlevel 1 (
    echo ERROR: could not move "dist\%APPNAME%" to "%RELEASE_DIR%" - a file may be locked.
    if exist "%RELEASE_DIR%.old" move "%RELEASE_DIR%.old" "%RELEASE_DIR%" >nul 2>&1
    popd
    exit /b 1
)
rmdir /s /q "%RELEASE_DIR%.old" 2>nul

rem config.ini holds the station's database connection and is edited in the field,
rem so it has to stay beside the exe - which is where each app looks once frozen.
echo Copying config.ini...
copy /y "config.ini" "%RELEASE_DIR%\config.ini" >nul
if errorlevel 1 (
    echo Could not copy config.ini. Exiting.
    popd
    exit /b 1
)

rem ---------------------------------------------------------------- per app ---
rem Each app-specific step runs in its own subroutine: the Python one-liners below
rem pack a ").": inside a ( ... ) block cmd would read that as the block end.
if /i "%APP_DIR%"=="SkSB_Main" (
    call :extra_main
    if errorlevel 1 ( popd & exit /b 1 )
)
if /i "%APP_DIR%"=="SkSB_BS" (
    call :extra_bs
    if errorlevel 1 ( popd & exit /b 1 )
)
if /i "%APP_DIR%"=="SkSB_PC" (
    call :extra_pc
    if errorlevel 1 ( popd & exit /b 1 )
)
if /i "%APP_DIR%"=="SkSB_WD" (
    call :extra_wd
    if errorlevel 1 ( popd & exit /b 1 )
)
if /i "%APP_DIR%"=="SkSB_BC" (
    call :extra_bc
    if errorlevel 1 ( popd & exit /b 1 )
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

echo Release ready: release\%APPNAME%
popd
exit /b 0


rem ---------------------------------------------------------------------------
rem  per-app build steps (run from the app folder, with RELEASE_DIR / PYTHON set)
rem ---------------------------------------------------------------------------

rem DB manager: start the activity log with just its header row (read from the app
rem so it cannot drift out of sync with the code).
:extra_main
echo Resetting the activity log to its header row...
"%PYTHON%" -c "import csv, sys; from logger import HEADERS; f=open(sys.argv[1], 'w', newline='', encoding='utf-8'); csv.writer(f).writerow(HEADERS); f.close()" "%RELEASE_DIR%\activity_log.csv"
if errorlevel 1 exit /b 1
exit /b 0

rem Battery sorter: ship the offline data\ folder, then reset its activity log.
:extra_bs
echo Copying data\ ...
xcopy "data" "%RELEASE_DIR%\data\" /e /i /y /q
if errorlevel 1 exit /b 1
echo Resetting the activity log to its header row...
"%PYTHON%" -c "import csv, os, sys; from tab_log import LogTab; f=open(os.path.join(sys.argv[1], 'data', 'activity_log.csv'), 'w', newline='', encoding='utf-8'); csv.writer(f).writerow(LogTab.HEADERS); f.close()" "%RELEASE_DIR%"
if errorlevel 1 exit /b 1
exit /b 0

rem Welding tool: ship products\ and create the empty scan\ drop folder.
:extra_wd
echo Copying products\ ...
xcopy "products" "%RELEASE_DIR%\products\" /e /i /y /q
if errorlevel 1 exit /b 1
echo Creating an empty scan folder...
mkdir "%RELEASE_DIR%\scan" 2>nul
if not exist "%RELEASE_DIR%\scan" exit /b 1
exit /b 0

rem Polarity checker: ship the model folder named by config.ini's model_dir.
:extra_pc
setlocal
set "MODEL_DIR="
for /f "tokens=1,* delims==" %%a in ('findstr /r /c:"^model_dir" "config.ini"') do set "MODEL_DIR=%%b"
for /f "tokens=*" %%a in ("%MODEL_DIR%") do set "MODEL_DIR=%%a"
if "%MODEL_DIR%"=="" (
    echo ERROR: could not read model_dir from config.ini.
    exit /b 1
)
if not exist "%MODEL_DIR%\*.pt" (
    echo WARNING: no .pt model in "%MODEL_DIR%" - the release will not be able to detect anything.
    exit /b 0
)
echo Copying "%MODEL_DIR%" ...
xcopy "%MODEL_DIR%" "%RELEASE_DIR%\%MODEL_DIR%\" /e /i /y /q
if errorlevel 2 ( echo Could not copy the model folder. & exit /b 1 )
exit /b 0

rem BC station: create the empty data\ folder and start the activity log with just
rem its header row (read from the app so it cannot drift out of sync with the code).
:extra_bc
echo Creating an empty data folder...
mkdir "%RELEASE_DIR%\data" 2>nul
echo Resetting the activity log to its header row...
"%PYTHON%" -c "import csv, sys; from logger import HEADERS; f=open(sys.argv[1], 'w', newline='', encoding='utf-8'); csv.writer(f).writerow(HEADERS); f.close()" "%RELEASE_DIR%\data\activity_log.csv"
if errorlevel 1 exit /b 1
exit /b 0

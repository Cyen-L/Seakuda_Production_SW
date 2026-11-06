@echo off
setlocal

rem ===========================================================================
rem  Seakuda production line - build the workstation apps.
rem
rem    build.bat                      build all eight apps
rem    build.bat main|bs|pc|wd|bc|hp|ft|bts   build a single app

rem  Each app is packaged from its own folder with the repository's env\ interpreter,
rem  so all eight bundles carry the same library versions (see requirements.txt).
rem  The monorepo root is passed to PyInstaller via --paths so the shared\
rem  package is bundled. A release lands in release\<Name>\ at the repo root, with a
rem  version.txt beside the exe recording its version and build date.
rem
rem  The version is not spelled out here: each app's own version.txt - the file that
rem  also holds its changelog - is the one place it is kept, and the release's copy is
rem  written from it, so the two can never disagree.
rem ===========================================================================

rem Always run from the repository root so every relative path resolves.
cd /d "%~dp0"
set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"

set "WHICH=%~1"
if "%WHICH%"=="" set "WHICH=all"

rem The build date goes into version.txt beside each release.
for /f "delims=" %%i in ('powershell -NoProfile -Command "Get-Date -Format yyyy-MM-dd"') do set "BUILD_DATE=%%i"
if "%BUILD_DATE%"=="" (
    echo Could not determine the build date. Exiting.
    exit /b 1
)

if /i "%WHICH%"=="all" (
    call :build SkSB_Main "Seakuda Production DB Manager"
    call :build SkSB_BS   "Seakuda Battery Sorter"
    call :build SkSB_PC   "Seakuda Polarity Checker"
    call :build SkSB_WD   "Seakuda Welding Data Tool"
    call :build SkSB_BC   "Seakuda BC Assembly"
    call :build SkSB_HP   "Seakuda HiPot Station"
    call :build SkSB_FT   "Seakuda Functional Test"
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
) else if /i "%WHICH%"=="hp" (
    call :build SkSB_HP   "Seakuda HiPot Station"
) else if /i "%WHICH%"=="ft" (
    call :build SkSB_FT   "Seakuda Functional Test"
) else if /i "%WHICH%"=="bts" (
    call :build BTS       "Battery Testing Software"
) else (
    echo Unknown app "%WHICH%". Use: build.bat [main^|bs^|pc^|wd^|bc^|hp^|ft^|bts]
    exit /b 1
)

rem The battery test station is built last, and only where its folder exists, so a
rem checkout that does not carry apps\BTS still builds the other seven instead of
rem stopping on a folder that is not there.
if /i "%WHICH%"=="all" if exist "apps\BTS" call :build BTS "Battery Testing Software"
if /i "%WHICH%"=="all" if not exist "apps\BTS" echo Skipping BTS - no apps\BTS folder.

rem A subroutine can fail without stopping the run - the FT debug guard does, and so
rem does anything that goes wrong before packaging. Report it and leave with a non-zero
rem code rather than printing Done over a release that was never made.
if errorlevel 1 (
    echo.
    echo The build did not finish - see the message above.
    pause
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
rem The release folder is the app name alone - no date. Rebuilding an app replaces the
rem same folder, and version.txt inside it records the version and build date, so the
rem station always runs release\<Name>\ instead of hunting for the newest dated one.
set "APPNAME=%PRETTY%"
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

rem The version lives in this app's own version.txt - the same file that holds its
rem changelog - so the number is edited in one place only, and the copy written beside
rem the exe is never a second, drifting source. A missing file, or a line that is not
rem "VERSION = <major>.<minor>.<patch>", stops the build here, before anything is
rem packaged, rather than producing a release that cannot say what it is.
if not exist "version.txt" (
    echo ERROR: apps\%APP_DIR%\version.txt is missing - every app keeps its version there.
    popd
    exit /b 1
)
set "VERSION="
for /f "usebackq tokens=1,* delims==" %%a in (`findstr /b /c:"VERSION" "version.txt"`) do set "VERSION=%%b"
for /f "tokens=*" %%a in ("%VERSION%") do set "VERSION=%%a"
"%PYTHON%" -c "import re, sys; sys.exit(0 if re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', sys.argv[1]) else 1)" "%VERSION%"
if errorlevel 1 (
    echo ERROR: apps\%APP_DIR%\version.txt needs a line like "VERSION = 1.0.0".
    popd
    exit /b 1
)

rem Only the welding tool needs an extra hidden import (pandas loads xlrd by name,
rem which PyInstaller's static analysis cannot follow).
set "EXTRA="
if /i "%APP_DIR%"=="SkSB_WD" set "EXTRA=--hidden-import xlrd"

rem The battery test station resolves its USB/VISA/CAN backends at runtime, and libusb
rem looks its own version up through pkg_about - imported with a dynamic __import__()
rem that PyInstaller cannot see - while pkg_about/utlx read .dist-info files that are
rem not copied by default. Without these the released exe cannot "import libusb" and
rem the USB relay boards silently enumerate as an empty list.
if /i "%APP_DIR%"=="BTS" set "EXTRA=--hidden-import pyvisa --hidden-import EasyMCP2221 --hidden-import minimalmodbus --hidden-import can.interfaces.pcan --collect-all libusb --hidden-import pkg_about --hidden-import utlx --copy-metadata pkg_about --copy-metadata libusb --copy-metadata py-utlx"

rem FT can be told to run without the database and with simulated instruments
rem ([debug] in its config.ini). config.ini is copied into the release as-is, so a
rem station built from a debug copy would quietly stop recording results - refuse
rem here instead of finding out in the field.
if /i "%APP_DIR%"=="SkSB_FT" (
    "%PYTHON%" -c "import configparser, sys; c = configparser.ConfigParser(); c.read('config.ini'); v = c.get('debug', 'enabled', fallback='false').strip().lower(); sys.exit(0 if v in ('true', '1', 'yes') else 1)"
    if not errorlevel 1 (
        echo ERROR: config.ini has [debug] enabled - a debug copy must not be released.
        echo        Set [debug] enabled = false ^(and simulate_devices = false^), then build again.
        popd
        exit /b 1
    )
)

rem The battery test station imports every runtime dependency at start-up; a build made
rem by an interpreter without them still "succeeds" and only fails later, silently, on
rem the station PC - refuse here instead.
if /i "%APP_DIR%"=="BTS" (
    "%PYTHON%" -c "import pyvisa, serial, minimalmodbus, can, EasyMCP2221, pyhid_usb_relay, libusb" >nul 2>&1
    if errorlevel 1 (
        echo ERROR: "%PYTHON%" cannot import the BTS runtime dependencies.
        echo        Install them first:
        echo            env\Scripts\python -m pip install -r requirements.txt
        popd
        exit /b 1
    )
)

rem The battery specs are a data file inside shared\, and --paths only teaches PyInstaller
rem about modules - a bundled shared\battery_specs.py would otherwise find no data\ beside
rem it. The --add-data below (quoted inline, because ROOT contains spaces) ships it to the
rem same relative place the module looks in: shared\data.

rem Delete this app's previous release before packaging, so the new build starts from a
rem clean folder. If it cannot be removed - the app is still running, or a shell/Explorer
rem is sitting inside it - stop here rather than build on top of a folder about to be
rem replaced.
if exist "%RELEASE_DIR%" (
    echo Removing the previous release of %PRETTY%...
    rmdir /s /q "%RELEASE_DIR%" 2>nul
    if exist "%RELEASE_DIR%" (
        echo ERROR: could not delete "%RELEASE_DIR%" - close the app and any Explorer/terminal open inside it, then retry.
        popd
        exit /b 1
    )
)

echo.
echo ===== %APPNAME% =====
echo Packaging with PyInstaller...
"%PYTHON%" -m PyInstaller --name "%APPNAME%" --onedir --windowed --noconfirm --paths "%ROOT%" --add-data "%ROOT%\shared\data;shared\data" %EXTRA% main.py
if errorlevel 1 (
    echo PyInstaller failed for %APP_DIR%.
    popd
    exit /b 1
)

rem This app's previous release was deleted before packaging, so there is nothing to
rem move aside: the new build simply takes its place.
if not exist "%ROOT%\release" mkdir "%ROOT%\release"
echo Moving "dist\%APPNAME%" to "%RELEASE_DIR%"...
move "dist\%APPNAME%" "%RELEASE_DIR%"
if errorlevel 1 (
    echo ERROR: could not move "dist\%APPNAME%" to "%RELEASE_DIR%" - a file may be locked.
    popd
    exit /b 1
)

rem Record what this release is, beside the exe: name, version and build date.
echo Writing version.txt...
> "%RELEASE_DIR%\version.txt" (
    echo %PRETTY%
    echo V%VERSION%
    echo Built %BUILD_DATE%
)

rem config.ini holds the station's database connection and is edited in the field,
rem so it has to stay beside the exe - which is where each app looks once frozen.
rem The battery test station keeps its configuration in a config\ folder instead,
rem which :extra_bts ships.
if /i not "%APP_DIR%"=="BTS" (
    echo Copying config.ini...
    copy /y "config.ini" "%RELEASE_DIR%\config.ini" >nul
    if errorlevel 1 (
        echo Could not copy config.ini. Exiting.
        popd
        exit /b 1
    )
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
if /i "%APP_DIR%"=="SkSB_HP" (
    call :extra_hp
    if errorlevel 1 ( popd & exit /b 1 )
)
if /i "%APP_DIR%"=="SkSB_FT" (
    call :extra_ft
    if errorlevel 1 ( popd & exit /b 1 )
)
if /i "%APP_DIR%"=="BTS" (
    call :extra_bts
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

rem HiPot station: create the empty data\ folder and start the activity log with
rem just its header row (read from the app so it cannot drift out of sync with the code).
:extra_hp
echo Creating an empty data folder...
mkdir "%RELEASE_DIR%\data" 2>nul
echo Resetting the activity log to its header row...
"%PYTHON%" -c "import csv, sys; from logger import HEADERS; f=open(sys.argv[1], 'w', newline='', encoding='utf-8'); csv.writer(f).writerow(HEADERS); f.close()" "%RELEASE_DIR%\data\activity_log.csv"
if errorlevel 1 exit /b 1
exit /b 0

rem Functional Test station: create the empty data\ folder, start the activity log
rem with just its header row, and ship the whole test_step tree - every model's step
rem table, the limits above it and the pictures the steps name. config.ini only names
rem the model, so the folder layout is the program and has to travel with it.
:extra_ft
echo Creating an empty data folder...
mkdir "%RELEASE_DIR%\data" 2>nul
echo Resetting the activity log to its header row...
"%PYTHON%" -c "import csv, sys; from logger import HEADERS; f=open(sys.argv[1], 'w', newline='', encoding='utf-8'); csv.writer(f).writerow(HEADERS); f.close()" "%RELEASE_DIR%\data\activity_log.csv"
if errorlevel 1 exit /b 1
if exist "test_step" (
    echo Copying test_step - step tables, limits and pictures...
    rem The .psd files are where the pictures are drawn; they are not part of a release.
    robocopy "test_step" "%RELEASE_DIR%\test_step" /E /XF *.psd /NFL /NDL /NJH /NJS /NP >nul
    rem Robocopy calls 0-7 success (7 means "files copied, extra files present"); 8 and up are errors.
    if errorlevel 8 exit /b 1
) else (
    echo WARNING: no test_step folder - the released station will have no test program.
)
if exist "scripts" (
    echo Copying scripts - the files a SCRIPTING step runs...
    robocopy "scripts" "%RELEASE_DIR%\scripts" /E /NFL /NDL /NJH /NJS /NP >nul
    if errorlevel 8 exit /b 1
)
exit /b 0

rem Battery test station: ship the config\ folder (device list, step tables, DSP
rem images) and the scripts\ folder a SCRIPTING step runs, and start with an empty
rem results\ folder - the build machine's own test history stays out of the release,
rem and the application appends history.csv there from its first run on.
:extra_bts
echo Copying config\ ...
xcopy "config" "%RELEASE_DIR%\config\" /e /i /y /q
if errorlevel 1 exit /b 1
if exist "scripts" (
    echo Copying scripts\ ...
    xcopy "scripts" "%RELEASE_DIR%\scripts\" /e /i /y /q
    if errorlevel 1 exit /b 1
)
echo Creating an empty results folder...
mkdir "%RELEASE_DIR%\results" 2>nul
if not exist "%RELEASE_DIR%\results" exit /b 1
exit /b 0

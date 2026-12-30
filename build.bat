@echo off
setlocal

rem ===========================================================================
rem  Seakuda production line - build the workstation apps.
rem
rem    build.bat                      build every app (FT engineer package included) + the DB bundle
rem    build.bat main|bs|pc|wd|bc|hp|bts   build a single app
rem    build.bat ft                   build every FT operator variant in variants.csv
rem    build.bat ft <type> <model>    build one FT operator variant (e.g. ft pcba 905051)
rem    build.bat eng                  build the FT engineer package (Seakuda Functional Test - Eng)
rem    build.bat ft-eng               the old name for eng; builds the same package
rem    build.bat db                 build only the DB deployment bundle
rem
rem  The DB bundle is not an application: release\DB holds Server\ (Linux scripts,
rem  SQL and ops docs for the database server) and Jumpbox\ (Grafana provisioning,
rem  the station probe and the Metabase files). It is written by :build_db.

rem  Each app is packaged from its own folder with the repository's env\ interpreter,
rem  so all eight bundles carry the same library versions (see requirements.txt).
rem  The monorepo root is passed to PyInstaller via --paths so the shared\
rem  package is bundled. A release lands in release\<Name>\ at the repo root, with a
rem  version.txt beside the exe recording its title, VERSION, REVISION, build date and
rem  full changelog.
rem
rem  The version is not spelled out here: each app's own version.txt - the file that
rem  also holds its revision and changelog - is the one place it is kept, and the
rem  release's copy is written whole from it (plus the build date), so the two can
rem  never disagree.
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
    call :build SkSB_FT   "Seakuda Functional Test - Eng" ENGINEER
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
    rem FT is one package per unit model; the engineer package is a separate build
    rem target (build.bat eng). Two flat ifs, not an if/else inside this block - cmd
    rem mis-parses nesting here.
    if "%~2"=="" call :build_ft_variants
    if not "%~2"=="" call :build_ft_one "%~2" "%~3"
    if errorlevel 1 exit /b 1
) else if /i "%WHICH%"=="eng" (
    call :build SkSB_FT   "Seakuda Functional Test - Eng" ENGINEER
) else if /i "%WHICH%"=="ft-eng" (
    call :build SkSB_FT   "Seakuda Functional Test - Eng" ENGINEER
) else if /i "%WHICH%"=="bts" (
    call :build BTS       "Battery Testing Software"
) else if /i "%WHICH%"=="db" (
    call :build_db
) else (
    echo Unknown target "%WHICH%". Use: build.bat [all^|main^|bs^|pc^|wd^|bc^|hp^|bts^|ft^|eng^|ft-eng^|db]
    exit /b 1
)

rem The battery test station is built last, and only where its folder exists, so a
rem checkout that does not carry apps\BTS still builds the other seven instead of
rem stopping on a folder that is not there.
if /i "%WHICH%"=="all" if exist "apps\BTS" call :build BTS "Battery Testing Software"
if /i "%WHICH%"=="all" if not exist "apps\BTS" echo Skipping BTS - no apps\BTS folder.

rem The deployment bundle for the two machines that are not stations. It has no
rem packaging step of its own - it is a copy of scripts, SQL and provisioning
rem files - so it runs after the apps and does not touch env\ or PyInstaller.
if /i "%WHICH%"=="all" call :build_db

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
rem  :build <AppFolder> <PrettyName> [FtTestType] [FtModel] [FtRevision]
rem
rem  The last three are FT only: one package per (test_type, model), named by
rem  variants.csv. FtTestType=ENGINEER selects the FT engineer package, which
rem  carries every program and starts main_eng.py instead of main.py.
rem ===========================================================================
:build
setlocal
set "APP_DIR=%~1"
set "PRETTY=%~2"
set "FT_TYPE=%~3"
set "FT_MODEL=%~4"
set "FT_REV=%~5"
set "ENTRY=main.py"
if /i "%APP_DIR%"=="SkSB_FT" if /i "%FT_TYPE%"=="ENGINEER" set "ENTRY=main_eng.py"
rem The release folder is the app name alone - no date. Rebuilding an app replaces the
rem same folder, and version.txt inside it records the version and build date, so the
rem station always runs release\<Name>\ instead of hunting for the newest dated one.
set "APPNAME=%PRETTY%"
set "RELEASE_DIR=%ROOT%\release\%APPNAME%"

rem The exe keeps the app's own name whatever the release folder is called. FT ships
rem one package per program, and every one of them holds the same
rem Seakuda Functional Test.exe; the folder, the title bar and variant.ini say which
rem program and revision that copy is. The engineer package is also an FT release,
rem starting main_eng.py instead of main.py.
set "EXE_NAME=%PRETTY%"
if /i "%APP_DIR%"=="SkSB_FT" set "EXE_NAME=Seakuda Functional Test"
if /i "%APP_DIR%"=="BTS" set "EXE_NAME=Battery Testing Software"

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

rem The version and revision live in this app's own version.txt - the same file that
rem holds its changelog - so the numbers are edited in one place only, and the copy
rem written beside the exe is never a second, drifting source. A missing file, or a
rem line that is not "VERSION = <major>.<minor>.<patch>" / "REVISION = <n>", stops the
rem build here, before anything is packaged, rather than producing a release that cannot
rem say what it is.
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
set "REVISION="
for /f "usebackq tokens=1,* delims==" %%a in (`findstr /b /c:"REVISION" "version.txt"`) do set "REVISION=%%b"
for /f "tokens=*" %%a in ("%REVISION%") do set "REVISION=%%a"
"%PYTHON%" -c "import re, sys; sys.exit(0 if re.fullmatch(r'[1-9][0-9]*', sys.argv[1]) else 1)" "%REVISION%"
if errorlevel 1 (
    echo ERROR: apps\%APP_DIR%\version.txt needs a line like "REVISION = 1".
    popd
    exit /b 1
)

rem Only the welding tool needs an extra hidden import (pandas loads xlrd by name,
rem which PyInstaller's static analysis cannot follow).
set "EXTRA="
if /i "%APP_DIR%"=="SkSB_WD" set "EXTRA=--hidden-import xlrd"

rem The FT station drives the BPS supplies over a PCAN channel, and python-can picks
rem its interface by name at runtime - PyInstaller cannot see that import. The USB
rem relay boards need the same libusb/pkg_about/utlx handling as BTS: libusb reads
rem its version through __import__("pkg_about") and pyhid_usb_relay locates
rem x*64/libusb-1.0.dll under the libusb package, so without these a release
rem silently enumerates zero relay boards (New Connection's Serial list is empty).
if /i "%APP_DIR%"=="SkSB_FT" set "EXTRA=--hidden-import can --hidden-import can.interfaces.pcan --collect-all libusb --hidden-import pkg_about --hidden-import utlx --copy-metadata pkg_about --copy-metadata libusb --copy-metadata py-utlx"

rem The battery test station resolves its USB/VISA/CAN backends at runtime, and libusb
rem looks its own version up through pkg_about - imported with a dynamic __import__()
rem that PyInstaller cannot see - while pkg_about/utlx read .dist-info files that are
rem not copied by default. Without these the released exe cannot "import libusb" and
rem the USB relay boards silently enumerate as an empty list.
if /i "%APP_DIR%"=="BTS" set "EXTRA=--hidden-import pyvisa --hidden-import EasyMCP2221 --hidden-import minimalmodbus --hidden-import can.interfaces.pcan --collect-all libusb --hidden-import pkg_about --hidden-import utlx --copy-metadata pkg_about --copy-metadata libusb --copy-metadata py-utlx"

rem FT is built per variant: one operator package, one program, one revision. The
rem program and revision are written into variant.ini below, so a release cannot be
rem flipped from the field. FtTestType=ENGINEER is the separate engineer package:
rem every program, no database, main_eng.py.
rem
rem Flat if/goto rather than nested if-blocks: cmd mis-parses else-if chains inside a
rem parenthesised block, and this guard must stop the build with a clear message.
if /i not "%APP_DIR%"=="SkSB_FT" goto :build_guard_done
if /i "%FT_TYPE%"=="ENGINEER" goto :build_guard_done
if "%FT_TYPE%"=="" goto :guard_ft_incomplete
if "%FT_MODEL%"=="" goto :guard_ft_incomplete
if "%FT_REV%"=="" goto :guard_ft_incomplete

rem The release name is what people read on the station PC, so it has to end with the
rem same revision the build writes into variant.ini and the release's version.txt:
rem "... - Rev1" with revision = 1. The program row carries that number, so it replaces
rem the source version.txt's REVISION for this package.
"%PYTHON%" -c "import re, sys; sys.exit(0 if re.fullmatch(r'[1-9][0-9]*', sys.argv[1]) else 1)" "%FT_REV%"
if errorlevel 1 (
    echo ERROR: the revision of this FT row must be a whole number starting at 1.
    goto :build_guard_failed
)
"%PYTHON%" -c "import re, sys; sys.exit(0 if re.search(r' - Rev' + re.escape(sys.argv[2]) + r'$', sys.argv[1], re.I) else 1)" "%PRETTY%" "%FT_REV%"
if errorlevel 1 (
    echo ERROR: this release name must end with " - Rev%FT_REV%" - it is what the station PC shows.
    goto :build_guard_failed
)
"%PYTHON%" -c "import configparser, sys; c = configparser.ConfigParser(); c.read('config.ini'); sys.exit(0 if 'debug' in c else 1)"
if not errorlevel 1 goto :guard_ft_debug_section
rem A station built in bench mode would run with no device gate and write nothing to
rem ft_result - it would look like a released station and record nothing. Refuse it,
rem the same way a debug config used to be refused.
"%PYTHON%" -c "import configparser, sys; c = configparser.ConfigParser(); c.read('config.ini'); v = (c.get('bench', 'connection_check', fallback='true') or 'true').strip().lower(); sys.exit(0 if v in ('false', '0', 'no') else 1)"
if not errorlevel 1 goto :guard_ft_bench_section
set "REVISION=%FT_REV%"
goto :build_guard_done

:guard_ft_incomplete
echo ERROR: an FT release needs a test_type (PCBA, Functional, Final_First or
echo        Final_Second), a model and a revision - write "build.bat ft TYPE MODEL"
echo        for one, or "build.bat ft" for every row in variants.csv.
goto :build_guard_failed

:guard_ft_debug_section
echo ERROR: config.ini still has a [debug] section - FT has no database switch any more.
echo        Remove [debug]; an engineer runs the FT engineer package (build.bat eng) instead.
goto :build_guard_failed

:guard_ft_bench_section
echo ERROR: config.ini has [bench] connection_check = false - this rig is set up for
echo        bench debugging, so the station would not record its runs. Set it to true
echo        before building a station package.
goto :build_guard_failed

:build_guard_failed
popd
exit /b 1

:build_guard_done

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
echo Packaging %EXE_NAME%.exe with PyInstaller...
"%PYTHON%" -m PyInstaller --name "%EXE_NAME%" --onedir --windowed --noconfirm --paths "%ROOT%" --add-data "%ROOT%\shared\data;shared\data" %EXTRA% %ENTRY%
if errorlevel 1 (
    echo PyInstaller failed for %APP_DIR%.
    popd
    exit /b 1
)

rem This app's previous release was deleted before packaging, so there is nothing to
rem move aside: the new build simply takes its place. Antivirus and the search indexer
rem hold handles on the freshly written folder for a moment, so the first move can be
rem refused; retry it before reporting a lock.
if not exist "%ROOT%\release" mkdir "%ROOT%\release"
echo Moving "dist\%EXE_NAME%" to "%RELEASE_DIR%"...
for /l %%n in (1,1,5) do if not exist "%RELEASE_DIR%" (
    move "dist\%EXE_NAME%" "%RELEASE_DIR%" >nul 2>&1
    if exist "%RELEASE_DIR%" echo Moved.
    if not exist "%RELEASE_DIR%" ping -n 3 127.0.0.1 >nul
)
if not exist "%RELEASE_DIR%" (
    echo ERROR: could not move "dist\%EXE_NAME%" to "%RELEASE_DIR%" - a file may be locked.
    popd
    exit /b 1
)

rem Record what this release is, beside the exe: title, VERSION, REVISION, build date
rem and the full changelog, written from the app's own version.txt.
echo Writing version.txt...
"%PYTHON%" "%ROOT%\shared\app_version.py" "version.txt" "%RELEASE_DIR%\version.txt" --title "%PRETTY%" --revision "%REVISION%" --built "%BUILD_DATE%"
if errorlevel 1 (
    echo ERROR: could not write "%RELEASE_DIR%\version.txt".
    popd
    exit /b 1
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
echo Cleaning dist, build and "%EXE_NAME%.spec"...
for %%d in ("dist" "build") do for /l %%n in (1,1,5) do if exist %%d (
    rmdir /s /q %%d 2>nul
    if exist %%d ping -n 3 127.0.0.1 >nul
)
for %%d in ("dist" "build") do if exist %%d echo WARNING: could not delete %%d - please remove it manually.
if exist "%EXE_NAME%.spec" del /q "%EXE_NAME%.spec"

echo Release ready: release\%APPNAME%
popd
exit /b 0


rem ---------------------------------------------------------------------------
rem  per-app build steps (run from the app folder, with RELEASE_DIR / PYTHON set)
rem ---------------------------------------------------------------------------

rem ===========================================================================
rem  FT variants - apps\SkSB_FT\variants.csv is the list of what gets released.
rem
rem    release,test_type,model,revision
rem    Seakuda Functional Test - PCBA - 905051 - Rev1,PCBA,905051,1
rem
rem  One row, one release folder. The name in the first column is the exe name and
rem  the folder under release\; it is what the station PC shows in Explorer.
rem ===========================================================================
:build_ft_variants
setlocal
if not exist "apps\SkSB_FT\variants.csv" (
    echo ERROR: apps\SkSB_FT\variants.csv is missing - it lists every FT release.
    exit /b 1
)
for /f "usebackq skip=1 tokens=1-4 delims=," %%a in ("apps\SkSB_FT\variants.csv") do (
    if not "%%a"=="" (
        echo.
        echo ===== FT variant %%a - %%b %%c =====
        call :build SkSB_FT "%%a" "%%b" "%%c" "%%d"
        if errorlevel 1 exit /b 1
    )
)
exit /b 0

rem One variant, chosen by its test_type and model: build.bat ft pcba 905051.
:build_ft_one
setlocal
set "WANT_TYPE=%~1"
set "WANT_MODEL=%~2"
if "%WANT_MODEL%"=="" (
    echo ERROR: use "build.bat ft ^<test_type^> ^<model^>" for one variant,
    echo        or "build.bat ft" for every row in variants.csv.
    exit /b 1
)
set "FOUND="
for /f "usebackq skip=1 tokens=1-4 delims=," %%a in ("apps\SkSB_FT\variants.csv") do (
    if /i "%%b"=="%WANT_TYPE%" if "%%c"=="%WANT_MODEL%" (
        set "FOUND=1"
        call :build SkSB_FT "%%a" "%%b" "%%c" "%%d"
        if errorlevel 1 exit /b 1
    )
)
if not defined FOUND (
    echo ERROR: no row in apps\SkSB_FT\variants.csv for %WANT_TYPE% %WANT_MODEL%.
    exit /b 1
)
exit /b 0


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
rem with just its header row, write variant.ini (what this build IS), and ship the
rem test program. A release carries exactly one program - its model folder (or its
rem flat table) and the limits above it - so a station cannot run another model's
rem program even if variant.ini is edited.
:extra_ft
if /i "%FT_TYPE%"=="ENGINEER" goto :extra_ft_engineer
echo Creating an empty data folder...
mkdir "%RELEASE_DIR%\data" 2>nul
echo Resetting the activity log to its header row...
"%PYTHON%" -c "import csv, sys; from logger import HEADERS; f=open(sys.argv[1], 'w', newline='', encoding='utf-8'); csv.writer(f).writerow(HEADERS); f.close()" "%RELEASE_DIR%\data\activity_log.csv"
if errorlevel 1 exit /b 1

echo Writing variant.ini - %FT_TYPE% %FT_MODEL% r%FT_REV%...
> "%RELEASE_DIR%\variant.ini" (
    echo [build]
    echo test_type = %FT_TYPE%
    echo model = %FT_MODEL%
    echo revision = %FT_REV%
)
if not exist "%RELEASE_DIR%\variant.ini" exit /b 1

rem This release's program only: a model folder holding test_step.csv and its
rem pictures, or a flat <model>.csv beside the limits.
if exist "test_step\%FT_TYPE%\%FT_MODEL%" (
    echo Copying test_step\%FT_TYPE%\%FT_MODEL% - this release's program...
    rem The .psd files are where the pictures are drawn; they are not part of a release.
    robocopy "test_step\%FT_TYPE%\%FT_MODEL%" "%RELEASE_DIR%\test_step\%FT_TYPE%\%FT_MODEL%" /E /XF *.psd /NFL /NDL /NJH /NJS /NP >nul
    rem Robocopy calls 0-7 success (7 means "files copied, extra files present"); 8 and up are errors.
    if errorlevel 8 exit /b 1
) else (
    if exist "test_step\%FT_TYPE%\%FT_MODEL%.csv" (
        echo Copying test_step\%FT_TYPE%\%FT_MODEL%.csv - this release's program...
        if not exist "%RELEASE_DIR%\test_step\%FT_TYPE%" mkdir "%RELEASE_DIR%\test_step\%FT_TYPE%"
        copy /y "test_step\%FT_TYPE%\%FT_MODEL%.csv" "%RELEASE_DIR%\test_step\%FT_TYPE%\%FT_MODEL%.csv" >nul
        if errorlevel 1 exit /b 1
    ) else (
        echo ERROR: no step table for %FT_TYPE% %FT_MODEL% under test_step.
        echo        Expected test_step\%FT_TYPE%\%FT_MODEL%.csv or test_step\%FT_TYPE%\%FT_MODEL%\test_step.csv.
        exit /b 1
    )
)
if exist "test_step\limits.csv" (
    echo Copying test_step\limits.csv - the named limits...
    if not exist "%RELEASE_DIR%\test_step" mkdir "%RELEASE_DIR%\test_step"
    copy /y "test_step\limits.csv" "%RELEASE_DIR%\test_step\limits.csv" >nul
    if errorlevel 1 exit /b 1
) else (
    echo WARNING: no test_step\limits.csv - PassCriteria that names a limit will fail on this release.
)
goto :extra_ft_common

:extra_ft_engineer
echo Creating an empty result folder...
mkdir "%RELEASE_DIR%\result" 2>nul
echo Writing variant.ini - engineer package...
> "%RELEASE_DIR%\variant.ini" (
    echo [build]
    echo role = engineer
)
if not exist "%RELEASE_DIR%\variant.ini" exit /b 1
echo Copying test_step - every program in this package...
robocopy "test_step" "%RELEASE_DIR%\test_step" /E /XF *.psd /NFL /NDL /NJH /NJS /NP >nul
if errorlevel 8 exit /b 1
goto :extra_ft_common

:extra_ft_common
if exist "scripts" (
    echo Copying scripts - the files a SCRIPTING step runs...
    robocopy "scripts" "%RELEASE_DIR%\scripts" /E /NFL /NDL /NJH /NJS /NP >nul
    if errorlevel 8 exit /b 1
)
rem The flash streams a FLASH_IMAGE step replays. They live beside config.ini, under
rem config\, because more than one program flashes a chip and each keeps its own .fs.
if exist "config\flash_stream" (
    echo Copying config\flash_stream - the files a FLASH_IMAGE step writes...
    robocopy "config\flash_stream" "%RELEASE_DIR%\config\flash_stream" /E /NFL /NDL /NJH /NJS /NP >nul
    if errorlevel 8 exit /b 1
) else (
    echo WARNING: no config\flash_stream folder - FLASH_IMAGE steps will fail on this release.
)
exit /b 0

rem Battery test station: ship the config\ folder and the scripts\ folder a
rem SCRIPTING step runs, and start with an empty results\ folder - the build
rem machine's own test history stays out of the release.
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


rem ===========================================================================
rem  :build_db - the deployment bundle for the database server and the jump box
rem
rem  Neither machine runs a PyInstaller app: the server runs shell scripts under
rem  cron and SQL in psql, the jump box runs Grafana/Metabase plus a scheduled
rem  PowerShell probe. So this is a copy job, split by target machine:
rem
rem    Server\   -> 192.168.100.2 (Linux, PostgreSQL 18)
rem    Jumpbox\  -> 192.168.100.99 (Windows: Grafana provisioning, probe, Metabase)
rem
rem  The ~1.3 GB Grafana/Metabase installers are NOT bundled; they live outside git
rem  in db\dashboards\jumpbox\packages\.
rem ===========================================================================
:build_db
setlocal
set "DB_RELEASE=%ROOT%\release\DB"
set "DB_SERVER=%DB_RELEASE%\Server"
set "DB_JUMPBOX=%DB_RELEASE%\Jumpbox"

echo.
echo ===== DB deployment bundle =====
if exist "%DB_RELEASE%" (
    echo Removing the previous bundle...
    rmdir /s /q "%DB_RELEASE%" 2>nul
    if exist "%DB_RELEASE%" (
        echo ERROR: could not delete "%DB_RELEASE%" - close any Explorer or terminal open inside it, then retry.
        exit /b 1
    )
)

mkdir "%DB_SERVER%\ops" 2>nul
mkdir "%DB_SERVER%\sql\migrations" 2>nul
mkdir "%DB_SERVER%\docs" 2>nul
mkdir "%DB_JUMPBOX%\provisioning\datasources" 2>nul
mkdir "%DB_JUMPBOX%\provisioning\dashboards" 2>nul
mkdir "%DB_JUMPBOX%\provisioning\alerting" 2>nul
mkdir "%DB_JUMPBOX%\probe" 2>nul
mkdir "%DB_JUMPBOX%\metabase" 2>nul

rem Scripts installed to /usr/local/bin on the database server. Listed one by one on
rem purpose: copying db\ops\*.sh would also ship collect_station_health.sh and
rem install_station_health.sh - they belong on a Linux probe host, and this project's
rem probe runs on the jump box - plus the three Python tools that stay on the machine
rem that develops and registers releases.
for %%f in (
    backup_production_db.sh
    base_backup_if_due.sh
    check_backup_health.sh
    restore_drill.sh
    sync_backup_offsite.sh
    collect_ops_metrics.sh
    collect_os_metrics.sh
    collect_query_calls.sh
    install_backup_checks.sh
    install_ops_metrics.sh
    install_ops_dashboard.sh
    deploy_ops.sh
    chrony-seakuda-lan.conf
) do (
    copy /y "db\ops\%%f" "%DB_SERVER%\ops\" >nul
    if errorlevel 1 (
        echo ERROR: could not copy "db\ops\%%f".
        exit /b 1
    )
)

rem SQL a fresh server needs, plus the migration history for reference. schema.sql is
rem a snapshot of the live database, not something this bundle runs, so it stays out.
for %%f in (
    station_roles.sql
    dashboard_readonly_role.sql
    ops_metrics.sql
    ops_dashboard_tables.sql
    preflight_checks.sql
) do (
    copy /y "db\sql\%%f" "%DB_SERVER%\sql\" >nul
    if errorlevel 1 (
        echo ERROR: could not copy "db\sql\%%f".
        exit /b 1
    )
)
copy /y "db\ops\harden_roles.sql" "%DB_SERVER%\sql\" >nul
if errorlevel 1 (
    echo ERROR: could not copy "db\ops\harden_roles.sql".
    exit /b 1
)
robocopy "db\sql\migrations" "%DB_SERVER%\sql\migrations" /E /NFL /NDL /NJH /NJS /NP >nul
if errorlevel 8 (
    echo ERROR: could not copy "db\sql\migrations".
    exit /b 1
)

rem Only the documents that describe this machine. The rest of db\docs\ is about the
rem product and the stations, and the repo already carries them.
for %%f in (
    ops_setup.md
    PostgreSQL.txt
) do (
    copy /y "db\docs\%%f" "%DB_SERVER%\docs\" >nul
    if errorlevel 1 (
        echo ERROR: could not copy "db\docs\%%f".
        exit /b 1
    )
)

rem The datasource file holding the real dash_ro password sits in jumpbox\packages\,
rem which is not in git. Fall back to the template so the bundle always has one.
if exist "db\dashboards\jumpbox\packages\production_db.yaml" (
    copy /y "db\dashboards\jumpbox\packages\production_db.yaml" "%DB_JUMPBOX%\provisioning\datasources\" >nul
) else (
    echo WARNING: no packages\production_db.yaml - shipping the template, fill in the dash_ro password.
    copy /y "db\dashboards\jumpbox\production_db.yaml.example" "%DB_JUMPBOX%\provisioning\datasources\" >nul
)
if errorlevel 1 (
    echo ERROR: could not copy the Grafana datasource file.
    exit /b 1
)

rem dashboards.yaml sits beside the jump box README, while the two dashboard JSONs
rem are generated into db\dashboards\ by build_ops_dashboard.py - hence two folders.
copy /y "db\dashboards\jumpbox\dashboards.yaml" "%DB_JUMPBOX%\provisioning\dashboards\" >nul
if errorlevel 1 (
    echo ERROR: could not copy "db\dashboards\jumpbox\dashboards.yaml".
    exit /b 1
)
for %%f in (
    grafana_ops_dashboard.json
    grafana_production_overview.json
) do (
    copy /y "db\dashboards\%%f" "%DB_JUMPBOX%\provisioning\dashboards\" >nul
    if errorlevel 1 (
        echo ERROR: could not copy "db\dashboards\%%f".
        exit /b 1
    )
)

copy /y "db\dashboards\jumpbox\alerting\backup_alerts.yaml" "%DB_JUMPBOX%\provisioning\alerting\" >nul
if errorlevel 1 (
    echo ERROR: could not copy the Grafana alerting file.
    exit /b 1
)

rem The station probe is the jump box's job: it is the only machine on this network
rem that can reach the station PCs, so the Windows variant travels with this bundle.
for %%f in (
    collect_station_health.ps1
    install_station_health.ps1
) do (
    copy /y "db\ops\%%f" "%DB_JUMPBOX%\probe\" >nul
    if errorlevel 1 (
        echo ERROR: could not copy "db\ops\%%f".
        exit /b 1
    )
)

for %%f in (
    Metabase.xml
    start-metabase.bat
) do (
    copy /y "db\dashboards\jumpbox\%%f" "%DB_JUMPBOX%\metabase\" >nul
    if errorlevel 1 (
        echo ERROR: could not copy "db\dashboards\jumpbox\%%f".
        exit /b 1
    )
)
rem The saved questions live with the other generated dashboard material, not in
rem jumpbox\ - that folder only holds what is copied to C:\dashboards by hand.
copy /y "db\dashboards\metabase_queries.sql" "%DB_JUMPBOX%\metabase\" >nul
if errorlevel 1 (
    echo ERROR: could not copy "db\dashboards\metabase_queries.sql".
    exit /b 1
)
copy /y "db\dashboards\jumpbox\README.md" "%DB_JUMPBOX%\README.md" >nul
if errorlevel 1 (
    echo ERROR: could not copy the jump box README.
    exit /b 1
)

rem Say what the bundle is and where each half goes, so a folder copied to the wrong
rem machine is spotted before anything is installed.
> "%DB_RELEASE%\version.txt" (
    echo Seakuda Production DB deployment
    echo Built %BUILD_DATE%
)
> "%DB_RELEASE%\README.txt" (
    echo Seakuda Production DB deployment - built %BUILD_DATE%
    echo.
    echo Server\   database server 192.168.100.2 - scripts for /usr/local/bin, SQL, ops docs
    echo Jumpbox\  jump box 192.168.100.99 - Grafana provisioning, station probe, Metabase files
    echo.
    echo Grafana and Metabase installers are not bundled: see db\dashboards\jumpbox\packages\.
    echo Step by step: Server\docs\ops_setup.md and Jumpbox\README.md
)

rem ---------------------------------------------------------------- upload ---
rem Two halves, two transports: the database server is Linux and takes scp over
rem SSH, the jump box is Windows and only answers SMB (22 is closed there).
rem Neither step fails the build - release\DB is already on disk - and each one
rem is guarded so a missing network/key/share just skips it.
rem
rem Server: ping decides whether this machine is on the production network at all.
rem -o BatchMode=yes is what keeps a build from stopping dead on a password prompt
rem (ssh asks on the terminal, so redirecting stdin does not help): without a key
rem the copy fails at once and the build carries on. Set the key up once:
rem   ssh-keygen -t ed25519            (press Enter three times)
rem   type %USERPROFILE%\.ssh\id_ed25519.pub | ssh seakuda@192.168.100.2 "mkdir -p ~/.ssh && cat >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys"
ping -n 1 -w 1000 192.168.100.2 >nul
if errorlevel 1 (
    echo 192.168.100.2 does not answer ping - the server half stays in release\DB.
    goto :db_upload_jumpbox
)

echo 192.168.100.2 answers ping - copying Server\ to seakuda@192.168.100.2:db-bundle\
ssh -o BatchMode=yes -o ConnectTimeout=5 -o StrictHostKeyChecking=accept-new seakuda@192.168.100.2 "mkdir -p db-bundle"
if errorlevel 1 (
    echo WARNING: cannot log in to seakuda@192.168.100.2 without a password prompt.
    echo          Set up a key once, then builds copy by themselves:
    echo            ssh-keygen -t ed25519
    echo            type %%USERPROFILE%%\.ssh\id_ed25519.pub ^| ssh seakuda@192.168.100.2 "mkdir -p ~/.ssh ^&^& cat ^>^> ~/.ssh/authorized_keys ^&^& chmod 600 ~/.ssh/authorized_keys"
    goto :db_upload_jumpbox
)
scp -o BatchMode=yes -o ConnectTimeout=5 -r "%DB_SERVER%" "seakuda@192.168.100.2:db-bundle/"
if errorlevel 1 (
    echo WARNING: scp to 192.168.100.2 failed - release\DB\Server was not copied.
    goto :db_upload_jumpbox
)
echo Copied to the database server: /home/seakuda/db-bundle/Server

:db_upload_jumpbox
rem The share is tested by existence rather than by ping: until it is created,
rem this step stays dormant. /MIR mirrors that one folder and touches nothing
rem else in the share. Credentials come from a 'net use' done once, not from here.
if not exist "\\192.168.100.99\db\" (
    echo \\192.168.100.99\db is not reachable - the jump box half stays in release\DB.
    goto :db_upload_done
)

echo Copying Jumpbox\ to \\192.168.100.99\db\DB\Jumpbox ...
robocopy "%DB_JUMPBOX%" "\\192.168.100.99\db\DB\Jumpbox" /MIR /NFL /NDL /NJH /NJS /NP >nul
rem Robocopy calls 0-7 success; 8 and up are errors.
if errorlevel 8 (
    echo WARNING: robocopy to the jump box failed - release\DB\Jumpbox was not copied.
    goto :db_upload_done
)
echo Copied to the jump box: \\192.168.100.99\db\DB\Jumpbox

:db_upload_done
echo Bundle ready: release\DB
exit /b 0

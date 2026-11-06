@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion

echo ============================================
echo Preparing to run repomix ...
echo ============================================

:: 1. Create output folder if not exists
if not exist "XML_Output" (
    mkdir "XML_Output"
    echo Created folder: XML_Output
)

:: 2. Get current date/time via PowerShell (format: YYYY-MM-DD_HH-MM-SS)
for /f "delims=" %%i in ('powershell -Command "Get-Date -Format 'yyyy-MM-dd_HH-mm-ss'"') do set datetime=%%i

:: 3. Compose output file path
set OUTPUT_FILE=XML_Output\%datetime%.xml
echo Output file: %OUTPUT_FILE%

:: 4. Run npx repomix
::    --format xml         output XML format
::    --include            only include specified dirs/files (comma separated)
::    --output             target output path
echo.
echo Running repomix, please wait ...
npx repomix --include "app,config,docs,domain,infrastructure,scripts,tests,ui,Developer_Notes.txt,README-OPERATOR.md,README.md,README.txt,main.py" --output "%OUTPUT_FILE%"

:: 5. Check result
if %errorlevel% equ 0 (
    echo.
    echo ============================================
    echo Success! XML file generated at:
    echo %OUTPUT_FILE%
    echo ============================================
) else (
    echo.
    echo Error occurred, please check messages above.
)

echo.
pause
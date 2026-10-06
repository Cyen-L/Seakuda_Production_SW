@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion

echo ============================================
echo Preparing to run repomix ...
echo ============================================

:: 1. Run npx repomix
::    --format xml         output XML format
::    --include            only include specified dirs/files (comma separated)
::    --output             target output path
echo.
echo Running repomix, please wait ...
npx repomix --ignore "env,dist,__pycache__,activity_log.csv,app.log" --output "%OUTPUT_FILE%"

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
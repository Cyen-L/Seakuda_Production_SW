@echo off
echo Packaging with PyInstaller...
python -m PyInstaller --name "Seakuda Polarity Checker" --onedir --windowed main.py
if errorlevel 1 (
    echo PyInstaller failed. Exiting.
    pause
    exit /b 1
)
echo Packaging complete. Moving .exe to current directory...
set "EXE_SRC=dist\Seakuda Polarity Checker\Seakuda Polarity Checker.exe"
set "EXE_DST=Seakuda Polarity Checker.exe"

if exist "%EXE_SRC%" (
    move "%EXE_SRC%" "%EXE_DST%"
    if errorlevel 1 (
        echo Failed to move .exe. Exiting.
        pause
        exit /b 1
    )
) else (
    echo Source .exe not found! Exiting.
    pause
    exit /b 1
)
echo Deleting dist folder and temporary files...
rmdir /s /q dist
rmdir /s /q build
del /q "Seakuda Polarity Checker.spec"
echo Cleanup complete! The final product is in the current directory.
pause
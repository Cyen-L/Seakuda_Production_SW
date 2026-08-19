@echo off
echo Packaging
python -m PyInstaller --name "Seakuda Polarity Checker" --onedir --windowed main.py
echo Packaging complete, cleaning up temporary files...
rmdir /s /q build
del /q "Seakuda Polarity Checker.spec"
copy config.ini "dist\Seakuda Polarity Checker\config.ini"
echo Cleanup complete! The final product is in the dist\Seakuda Polarity Checker V1.0 folder.
pause
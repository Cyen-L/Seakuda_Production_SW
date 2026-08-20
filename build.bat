@echo off
echo Packaging
python -m PyInstaller --name "Seakuda Battery Sorter" --onedir --windowed main.py
echo Packaging complete, cleaning up temporary files...
rmdir /s /q build
del /q "Seakuda Battery Sorter.spec"
copy config.ini "dist\Seakuda Battery Sorter\config.ini"
echo Cleanup complete! The final product is in the dist\Seakuda Battery Sorter V1.0 folder.
pause
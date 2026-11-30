@echo off
chcp 65001 >nul
echo [1/2] Ustanovka pygame i pyinstaller...
python -m pip install pygame pyinstaller
if errorlevel 1 goto :err
echo [2/2] Sborka exe...
python -m PyInstaller --onefile --noconsole --name TerritoryGame game.py
if errorlevel 1 goto :err
echo.
echo Gotovo! Igra: dist\TerritoryGame.exe
pause
exit /b 0
:err
echo Oshibka sborki. Proverte, chto Python dobavlen v PATH.
pause
exit /b 1

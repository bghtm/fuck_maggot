@echo off
REM Build the single-file desktop exe. Pure ASCII on purpose: cmd.exe + Chinese = mojibake.
chcp 65001 >nul
cd /d "%~dp0"

echo [1/2] generating icon ...
python tools\make_icon.py
if errorlevel 1 goto fail

echo [2/2] packaging with PyInstaller ...
python -m PyInstaller --noconfirm --clean --onefile --windowed ^
  --name fuck_maggot ^
  --icon assets\maggot.ico ^
  --add-data "config.toml;defaults" ^
  --add-data "lexicon.toml;defaults" ^
  --add-data "userscript\fuck_maggot_capture.user.js;defaults\userscript" ^
  --add-data "assets\maggot.ico;assets" ^
  --hidden-import fuck_maggot.desktop ^
  --hidden-import fuck_maggot.tray ^
  launcher.py
if errorlevel 1 goto fail

copy /y "dist\fuck_maggot.exe" "fuck_maggot.exe" >nul
echo.
echo DONE: fuck_maggot.exe  (dist\fuck_maggot.exe 是同一份)
echo 双击 fuck_maggot.exe 即可，没有命令行窗口。
pause
exit /b 0

:fail
echo.
echo BUILD FAILED
pause
exit /b 1

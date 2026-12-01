@echo off
REM Launch Edge with the fuck_maggot extension loaded. ASCII only on purpose.
chcp 65001 >nul
start "" "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe" ^
  --load-extension="C:\Users\31996\AppData\Local\fuck_maggot\edge-ext" ^
  --disable-features=DisableLoadExtensionCommandLineSwitch ^
  --no-first-run ^
  https://x.com/notifications

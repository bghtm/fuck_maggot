@echo off
chcp 65001 >nul
cd /d "%~dp0"
python -m fuck_maggot gui
if errorlevel 1 pause

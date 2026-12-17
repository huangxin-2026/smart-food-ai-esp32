@echo off
cd /d "%~dp0"
py "%~dp0smart_food_start_v10_10.py" %*
if errorlevel 1 pause

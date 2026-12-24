@echo off
cd /d "%~dp0"
python chess_pilot.py
if errorlevel 1 pause

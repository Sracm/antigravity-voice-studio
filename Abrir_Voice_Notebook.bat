@echo off
title Antigravity Voice Studio (Notebook)
where msedge >nul 2>nul
if %errorlevel%==0 (
    start "" msedge --app=http://localhost:5950/login --window-size=1100,760
    exit /b
)
where chrome >nul 2>nul
if %errorlevel%==0 (
    start "" chrome --app=http://localhost:5950/login --window-size=1100,760
    exit /b
)
start "" http://localhost:5950/login

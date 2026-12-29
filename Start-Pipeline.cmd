@echo off
title dvd-to-mp4 Pipeline Launcher
cd /d "%~dp0"
start "DVD Rip Watcher" /min powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0rip-watcher.ps1"
echo Started continuous rip-watcher.ps1 (auto-chains encode-batch.ps1 after each rip).
echo Catalog : %~dp0catalog.html
echo TXT Log : %~dp0pipeline-log.txt
timeout /t 4 >nul

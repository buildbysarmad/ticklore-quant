@echo off
powershell.exe -ExecutionPolicy Bypass -NoProfile -File "%~dp0scripts\stop.ps1" %*

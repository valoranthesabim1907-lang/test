@echo off
title HC Sunucu Durdur
echo Sunucu durduruluyor...
taskkill /f /im ngrok.exe >nul 2>&1
taskkill /f /fi "WINDOWTITLE eq HC-Flask" >nul 2>&1
for /f "tokens=5" %%a in ('netstat -aon 2^>nul ^| findstr ":5000 "') do taskkill /f /pid %%a >nul 2>&1
echo [OK] Sunucu durduruldu.
timeout /t 2 /nobreak >nul

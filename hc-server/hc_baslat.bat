@echo off
title HC Sunucu
set KLASOR=%~dp0
set CONFIG=%KLASOR%hc_server_config.json
set SERVER=%KLASOR%server.py
set LOG=%KLASOR%hc_sunucu.log
set NGROK=%KLASOR%..\ngrok.exe

if not exist "%CONFIG%" (
    echo [HATA] hc_server_config.json bulunamadi: %CONFIG%
    pause & exit /b 1
)
if not exist "%NGROK%" (
    echo [HATA] ngrok.exe bulunamadi: %NGROK%
    pause & exit /b 1
)

for /f "delims=" %%i in ('powershell -NoProfile -Command "($c=Get-Content '%CONFIG%'|ConvertFrom-Json).ngrok_token"') do set NGROK_TOKEN=%%i
for /f "delims=" %%i in ('powershell -NoProfile -Command "($c=Get-Content '%CONFIG%'|ConvertFrom-Json).ngrok_domain"') do set NGROK_DOMAIN=%%i
for /f "delims=" %%i in ('powershell -NoProfile -Command "($c=Get-Content '%CONFIG%'|ConvertFrom-Json).hc_secret"') do set HC_SECRET=%%i
set PORT=5000

set PYTHON_CMD=
python --version >nul 2>&1
if not errorlevel 1 set PYTHON_CMD=python
if "%PYTHON_CMD%"=="" (
    py --version >nul 2>&1
    if not errorlevel 1 set PYTHON_CMD=py
)
if "%PYTHON_CMD%"=="" (
    echo [HATA] Python bulunamadi!
    pause & exit /b 1
)

taskkill /f /im ngrok.exe >nul 2>&1
for /f "tokens=5" %%a in ('netstat -aon 2^>nul ^| findstr ":%PORT% "') do taskkill /f /pid %%a >nul 2>&1
timeout /t 2 /nobreak >nul

"%NGROK%" config add-authtoken %NGROK_TOKEN% >nul 2>&1
set HC_SECRET=%HC_SECRET%

echo [*] Flask baslatiliyor...
start "HC-Flask" /min cmd /c "set HC_SECRET=%HC_SECRET% && set PORT=%PORT% && %PYTHON_CMD% "%SERVER%" >> "%LOG%" 2>&1"

echo [*] 6 saniye bekleniyor...
timeout /t 6 /nobreak >nul

echo [*] Ngrok baslatiliyor...
start /b "" "%NGROK%" http --url=%NGROK_DOMAIN% %PORT% > "%KLASOR%ngrok.log" 2>&1

timeout /t 3 /nobreak >nul

echo.
echo ================================================
echo  SUNUCU HAZIR
echo  URL    : https://%NGROK_DOMAIN%
echo  Secret : %HC_SECRET%
echo.
echo  Bu pencereyi MINIMIZE edin, KAPATMAYIN.
echo  Durdurmak icin: hc_durdur.bat
echo ================================================
echo.

:canli
timeout /t 60 /nobreak >nul
goto canli
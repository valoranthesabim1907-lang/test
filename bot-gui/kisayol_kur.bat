@echo off
chcp 65001 >nul
title HC Bot - Kısayol Kurulumu

net session >nul 2>&1
if errorlevel 1 (
    powershell -Command "Start-Process cmd -ArgumentList '/c \"%~f0\"' -Verb RunAs"
    exit /b
)

set ROT=%~dp0
set EXE=%ROT%bot_gui.exe
set MASAUSTU=%PUBLIC%\Desktop
set VBS=%ROT%bot-instance-starter.vbs

echo.
echo  ================================================
echo   HC BOT KISAYOL KURULUMU
echo  ================================================
echo.

if not exist "%EXE%" (
    echo [HATA] bot_gui.exe bulunamadi!
    echo Önce build yapın veya exe'yi bu klasöre koyun.
    pause & exit /b 1
)

:: Kaç bot kısayolu oluşturulsun?
set /p BOT_ADET="Kaç bot kısayolu oluşturulsun? (1-5): "
if "%BOT_ADET%"=="" set BOT_ADET=2

echo.

for /l %%i in (1,1,%BOT_ADET%) do (
    :: Instance klasörü oluştur
    if not exist "%ROT%bot-instances\bot-%%i" mkdir "%ROT%bot-instances\bot-%%i"
    
    :: site_config.json kopyala (yoksa)
    if not exist "%ROT%bot-instances\bot-%%i\site_config.json" (
        copy "%ROT%resources\backend\site_config.json" "%ROT%bot-instances\bot-%%i\site_config.json" >nul 2>&1
    )
    
    :: Masaüstü kısayolu oluştur (VBS ile - pencere yok)
    powershell -NoProfile -Command ^
        "$s=(New-Object -COM WScript.Shell).CreateShortcut('%MASAUSTU%\HC Bot %%i.lnk');$s.TargetPath='wscript.exe';$s.Arguments='\"%VBS%\" %%i';$s.WorkingDirectory='%ROT%';$s.IconLocation='%EXE%,0';$s.Description='HC Bot %%i';$s.Save()"
    
    echo [OK] Masaüstüne "HC Bot %%i" kısayolu oluşturuldu
)

echo.
echo  ================================================
echo   KURULUM TAMAMLANDI
echo.
echo   Masaüstünde "HC Bot 1", "HC Bot 2"... kısayolları
echo   oluşturuldu. Her birine çift tıklayarak açın.
echo.
echo   Her bot bağımsız çalışır, farklı hesapla
echo   giriş yapabilirsiniz.
echo  ================================================
echo.
pause

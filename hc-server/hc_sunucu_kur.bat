@echo off
chcp 65001 >nul
title HC Sunucu Kurulum
echo.
echo  ================================================
echo   HC SUNUCU KURULUM
echo  ================================================
echo.

:: Python kontrolu
python --version >nul 2>&1
if errorlevel 1 (
    echo [HATA] Python bulunamadi!
    echo https://python.org adresinden Python 3.10+ kurun.
    echo Kurulumda "Add Python to PATH" secenegini isaretleyin.
    pause & exit /b 1
)
echo [OK] Python bulundu.

:: Pip paketleri
echo [*] Gerekli Python kutuphaneleri kuruluyor...
pip install flask flask-cors --quiet --break-system-packages 2>nul || pip install flask flask-cors --quiet
echo [OK] Kutuphaneler hazir.

:: Ngrok kontrolu
ngrok version >nul 2>&1
if errorlevel 1 (
    echo.
    echo [!] Ngrok bulunamadi.
    echo.
    echo  Yapilacaklar:
    echo  1. https://ngrok.com adresine girin, ucretsiz hesap acin
    echo  2. https://ngrok.com/download adresinden Windows ngrok.exe indirin
    echo  3. ngrok.exe dosyasini su klasore koyun: %~dp0
    echo  4. Bu scripti tekrar calistirin
    echo.
    pause & exit /b 1
)
echo [OK] Ngrok bulundu.

:: Config kontrolu
if not exist "%~dp0hc_server_config.json" (
    echo [HATA] hc_server_config.json bulunamadi!
    pause & exit /b 1
)

:: Config dolumu kontrolu
for /f "delims=" %%i in ('powershell -NoProfile -Command "($c=Get-Content '%~dp0hc_server_config.json'|ConvertFrom-Json).ngrok_token"') do set CHK_TOKEN=%%i
if "%CHK_TOKEN%"=="BURAYA_NGROK_TOKEN_YAZ" (
    echo.
    echo [!] hc_server_config.json duzenlenmemis!
    echo     Dosyayi acip asagidaki alanlari doldurun:
    echo     - ngrok_token  : ngrok dashboard'dan kopyalayin
    echo     - ngrok_domain : ngrok dashboard'dan kopyalayin  
    echo     - hc_secret    : istediginiz bir sifre yazin
    echo.
    start notepad "%~dp0hc_server_config.json"
    pause & exit /b 1
)
echo [OK] Config dosyasi hazir.

:: Gorev zamanlayicisina ekle (PC acilinca otomatik baslat)
echo [*] Baslangica ekleniyor...
schtasks /create /tn "HC_Sunucu" /tr "\"%~dp0hc_baslat.bat\"" /sc ONLOGON /ru "%USERNAME%" /rl HIGHEST /f >nul 2>&1
if errorlevel 1 (
    echo [UYARI] Gorev zamanlayicisi eklenemedi. Sunucuyu manuel baslatmaniz gerekecek.
) else (
    echo [OK] PC acildiginda otomatik baslatilacak.
)

echo.
echo  ================================================
echo   KURULUM TAMAMLANDI
echo.  
echo   Sunucuyu baslatmak icin: hc_baslat.bat
echo  ================================================
echo.
pause

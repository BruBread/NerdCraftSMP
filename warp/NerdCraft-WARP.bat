@echo off
setlocal
title NerdCraft lag fix (Cloudflare WARP 2023.9)

rem Installs the older Cloudflare WARP 2023.9.248.0 (the newer app is worse), registers it and connects.
rem The installer is Cloudflare's own signed MSI, rehosted unchanged on GitHub because it downloads faster there.

set "VER=23.9.248.0"
set "URL=https://github.com/BruBread/NerdCraftSMP/releases/download/pack/Cloudflare_WARP_2023.9.248.0.msi"
set "SHA=0642c4282ef56bec83aa928491b72f341e4ef11f09fb486437b38668e606733b"
set "MSI=%TEMP%\nerdcraft-warp-2023.9.248.0.msi"
set "CLI=%ProgramFiles%\Cloudflare\Cloudflare WARP\warp-cli.exe"

net session >nul 2>&1
if errorlevel 1 (
    echo Asking for admin rights to install WARP...
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)

rem Which WARP is installed now? (version + product code of any "Cloudflare WARP")
set "HAVE="
set "CODE="
for /f "usebackq tokens=1,2" %%a in (`powershell -NoProfile -Command "Get-ItemProperty 'HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*' -ErrorAction SilentlyContinue | Where-Object DisplayName -eq 'Cloudflare WARP' | Select-Object -First 1 | ForEach-Object { $_.DisplayVersion + ' ' + $_.PSChildName }"`) do (
    set "HAVE=%%a"
    set "CODE=%%b"
)

if "%HAVE%"=="%VER%" (
    echo WARP %VER% is already installed.
    goto register
)

echo [1/4] Downloading WARP %VER% ^(about 110 MB, a few minutes^)...
curl.exe -L --fail --retry 3 -o "%MSI%" "%URL%"
if errorlevel 1 goto fail_download

certutil -hashfile "%MSI%" SHA256 | findstr /i /x "%SHA%" >nul
if errorlevel 1 (
    echo The download is damaged or not the right file. Run this again.
    del "%MSI%" >nul 2>&1
    goto end
)

if defined CODE (
    echo [2/4] Removing your current WARP %HAVE% first...
    msiexec /x %CODE% /qn /norestart
)

echo [3/4] Installing WARP %VER%...
msiexec /i "%MSI%" /qn /norestart
if errorlevel 3011 goto fail_install
if errorlevel 3010 goto installed
if errorlevel 1 goto fail_install
:installed
del "%MSI%" >nul 2>&1

rem Wait up to 60 s for the WARP service to answer.
for /l %%i in (1,1,30) do (
    "%CLI%" status >nul 2>&1 && goto register
    ping -n 3 127.0.0.1 >nul
)

:register
echo [4/4] Signing up and connecting...
"%CLI%" --accept-tos account 2>nul | findstr /c:"Account type" >nul
if errorlevel 1 (
    "%CLI%" --accept-tos register
    if errorlevel 1 goto fail_register
)
"%CLI%" --accept-tos connect
ping -n 6 127.0.0.1 >nul
"%CLI%" --accept-tos status
echo.
echo Done. If it says Connected, start Minecraft and join as normal.
echo WARP stays on after a restart. Do NOT click "Update" if the WARP app offers one.
goto end

:fail_download
echo Download failed. Check your internet and run this again.
goto end

:fail_install
echo Installing failed. Restart your PC and run this again.
goto end

:fail_register
echo Signing up with Cloudflare failed.
echo Try: uninstall WARP in Settings ^> Apps, delete the folder C:\ProgramData\Cloudflare, then run this again.
echo Still broken? Screenshot this window and send it in Discord.

:end
echo.
pause

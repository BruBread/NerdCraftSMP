@echo off
title NerdCraft connection fix
rem Signs WARP up with Cloudflare and connects it. Fixes lag and falling through the world on bad routes (PLDT).
set "CLI=%ProgramFiles%\Cloudflare\Cloudflare WARP\warp-cli.exe"
if not exist "%CLI%" (
    echo Install WARP first: https://one.one.one.one
    echo Then run this file again.
    goto end
)
"%CLI%" --accept-tos registration new
"%CLI%" --accept-tos connect
"%CLI%" --accept-tos status
echo.
echo If it says Connected, start Minecraft and join as normal.
:end
echo.
pause

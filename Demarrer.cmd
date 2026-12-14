@echo off
setlocal
cd /d "%~dp0"
where npm.cmd >nul 2>nul
if errorlevel 1 (
  echo Installez Node.js 24 avec npm depuis https://nodejs.org/ puis relancez ce fichier.
  pause
  exit /b 1
)
call npm.cmd start
if errorlevel 1 (
  echo Echec du demarrage. Consultez le message ci-dessus et le README.
  pause
  exit /b 1
)

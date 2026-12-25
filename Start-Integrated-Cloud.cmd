@echo off
setlocal
cd /d "%~dp0"
if not exist frontend\src\App.tsx goto fail
if not exist backend\main.py goto fail
pushd frontend
if not exist node_modules\.bin\vite.cmd (
 call npm ci
 if errorlevel 1 goto buildfail
)
call node_modules\.bin\vite.cmd build --mode api --outDir dist-portal
if errorlevel 1 goto buildfail
popd
wsl.exe -d Ubuntu-24.04 --cd "%CD%" -- bash integration/start-portal.sh
if errorlevel 1 pause
exit /b
:buildfail
popd
:fail
echo Project could not start. Copy the error above.
pause
exit /b 1

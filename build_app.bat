@echo off
cd /d "%~dp0"
call .venv\Scripts\activate
python -m pip install -r requirements.txt pyinstaller
pyinstaller --noconfirm --clean --distpath dist --workpath build packaging\STRATOS.spec
if errorlevel 1 exit /b 1
copy /Y config.yaml dist\STRATOS\config.yaml >nul

powershell -NoProfile -ExecutionPolicy Bypass -Command "$ws = New-Object -ComObject WScript.Shell; $exe = (Resolve-Path 'dist\STRATOS\STRATOS.exe').Path; $wd = (Resolve-Path 'dist\STRATOS').Path; $ico = (Resolve-Path 'assets\stratos.ico').Path; $desktop = Join-Path ([Environment]::GetFolderPath('Desktop')) 'STRATOS.lnk'; $start = Join-Path ([Environment]::GetFolderPath('Programs')) 'STRATOS.lnk'; foreach ($p in @($desktop, $start)) { $sc = $ws.CreateShortcut($p); $sc.TargetPath = $exe; $sc.WorkingDirectory = $wd; $sc.IconLocation = $ico; $sc.Description = 'STRATOS Voice & Desktop AI Agent'; $sc.Save() }"
echo.
echo Built: dist\STRATOS\STRATOS.exe
echo Shortcuts added to Desktop and Start Menu.

@echo off
rem [INPUT] 当前用户目录内由安装器写入的 HANIS 安装标志。
rem [OUTPUT] 删除工具和快捷方式，保留用户项目。
rem [POS] Windows 测试包的卸载入口。
rem [PROTOCOL]: Update this header on change, then check AGENTS.md
setlocal
set "HANIS_TARGET=%LOCALAPPDATA%\Programs\HANIS"
if /I not "%~dp0"=="%HANIS_TARGET%\" exit /b 1
if not exist "%HANIS_TARGET%\.hanis-install" exit /b 1
tasklist /FI "IMAGENAME eq HANIS Depth.exe" /NH | findstr /I /C:"HANIS Depth.exe" >nul
if not errorlevel 1 (
  echo Close HANIS before uninstalling.
  exit /b 1
)
choice /C YN /M "Remove HANIS Depth from this user account"
if errorlevel 2 exit /b 0
powershell.exe -NoProfile -Command "$p=Join-Path ([Environment]::GetFolderPath('Programs')) 'HANIS Depth.lnk'; if(Test-Path -LiteralPath $p) { Remove-Item -LiteralPath $p }"
cd /d "%TEMP%"
rmdir /s /q "%HANIS_TARGET%"

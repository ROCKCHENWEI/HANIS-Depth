@echo off
rem [INPUT] Windows x64 的已解压离线包。
rem [OUTPUT] 启动本机用户安装程序。
rem [POS] HANIS 的 Windows 测试安装入口。
rem [PROTOCOL]: Update this header on change, then check AGENTS.md
setlocal
set "HANIS_TARGET=%LOCALAPPDATA%\Programs\HANIS"
set "HANIS_STAGE=%HANIS_TARGET%.pending-%RANDOM%-%RANDOM%"
if not exist "%~dp0payload\HANIS Depth.exe" (
  echo Extract the complete HANIS ZIP first.
  exit /b 1
)
if exist "%HANIS_TARGET%" (
  echo HANIS is already installed. Run Uninstall-HANIS.cmd from its folder before reinstalling.
  exit /b 1
)
robocopy "%~dp0payload" "%HANIS_STAGE%" /E /XJ /NFL /NDL /NJH /NJS /NP
if errorlevel 8 exit /b 1
copy "%~dp0Uninstall-HANIS.cmd" "%HANIS_STAGE%\Uninstall-HANIS.cmd" >nul
echo HANIS Depth>"%HANIS_STAGE%\.hanis-install"
move "%HANIS_STAGE%" "%HANIS_TARGET%" >nul
if errorlevel 1 exit /b 1
powershell.exe -NoProfile -Command "$s=New-Object -ComObject WScript.Shell; $p=Join-Path ([Environment]::GetFolderPath('Programs')) 'HANIS Depth.lnk'; $l=$s.CreateShortcut($p); $l.TargetPath=Join-Path $env:HANIS_TARGET 'HANIS Depth.exe'; $l.WorkingDirectory=$env:HANIS_TARGET; $l.Save()"
start "" "%HANIS_TARGET%\HANIS Depth.exe"
echo Installed to "%HANIS_TARGET%".

; [INPUT]: Windows 原生 Inno Setup 和完整离线 payload。
; [OUTPUT]: 低权限安装、分卷数据和系统卸载项。
; [POS]: Win11 x64 签名构建使用的安装清单。
; [PROTOCOL]: Update this header on change, then check AGENTS.md
#ifndef AppVersion
  #define AppVersion "0.1.0"
#endif
#ifndef Payload
  #define Payload "payload"
#endif
[Setup]
AppId=local.hanis.depth
AppName=HANIS Depth
AppVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\HANIS Depth
DefaultGroupName=HANIS Depth
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.22000
OutputBaseFilename=HANIS-Depth-Setup
DisableProgramGroupPage=yes
Compression=lzma2/fast
SolidCompression=no
DiskSpanning=yes
DiskSliceSize=1900000000
SlicesPerDisk=8
UninstallDisplayIcon={app}\HANIS Depth.exe
LicenseFile={#Payload}\resources\notices\LICENSE_MODEL
#ifdef SignCommand
SignTool=hanisSign
SignedUninstaller=yes
#endif

[Files]
Source: "{#Payload}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\HANIS Depth"; Filename: "{app}\HANIS Depth.exe"

; Inno Setup installer — build on Windows after build-exe.bat:
;   "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" installer.iss
#define MyAppName "ClipForge"
#define MyAppVersion "1.0.0"
#define MyAppPublisher "LiteLabs Studio"
#define MyAppExeName "ClipForge.exe"

[Setup]
AppId={{8F3A2C41-6B7D-4E9A-A1C2-9D4E5F607182}}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
OutputDir=dist
OutputBaseFilename=ClipForge-Setup
SetupIconFile=frontend\icon.ico
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"

[Files]
Source: "dist\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "README.md"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Launch ClipForge"; Flags: nowait postinstall skipifsilent

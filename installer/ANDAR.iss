; ANDAR per-user Windows installer.
;
; Built with Inno Setup 7 (free). It installs the self-contained PyInstaller
; folder (Python + SUMO + frontend + backend) under %LOCALAPPDATA%\Programs\ANDAR,
; so no administrator rights are required. User projects stay in
; %LOCALAPPDATA%\ANDAR\data and are preserved on uninstall.

#define MyAppName "ANDAR"
#define MyAppVersion "1.0.0"
#define MyAppPublisher "ANDAR"
#define MyAppExeName "ANDAR.exe"

[Setup]
AppId={{8D9F2C4A-6E31-4F0B-9A7D-3C2B1E5F7A90}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={localappdata}\Programs\ANDAR
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=ANDAR-Setup
SetupIconFile=..\frontend\public\andar.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
MinVersion=10.0
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional icons:"
Name: "launchapp"; Description: "Launch ANDAR after setup"; GroupDescription: "After setup:"

[Files]
Source: "..\dist\windows\ANDAR\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autodesktop}\ANDAR"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; IconFilename: "{app}\{#MyAppExeName}"; Tasks: desktopicon
Name: "{group}\ANDAR"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; IconFilename: "{app}\{#MyAppExeName}"
Name: "{group}\Uninstall ANDAR"; Filename: "{uninstallexe}"

[Run]
Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Description: "Launch ANDAR"; Flags: nowait postinstall skipifsilent; Tasks: launchapp

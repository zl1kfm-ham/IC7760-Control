; Inno Setup script - one installer for both programs:
;   IC7760 Control  (dist\IC7760 Control)   -> {app}
;   IC-9700 Control (dist\IC-9700 Control)  -> {app}\IC-9700 Control
; Each is a separate program with its own settings; tick the ones you want.
; Run via packaging\build.ps1 (it passes the versions), or:
;   ISCC /DAppVersion=0.8.6 /DVersion9700=0.1.0 packaging\installer.iss

#ifndef AppVersion
  #define AppVersion "0.8.6"
#endif
#ifndef Version9700
  #define Version9700 "0.1.0"
#endif
#define AppName "IC7760 Control"
#define AppExe "IC7760 Control.exe"
#define Name9700 "IC-9700 Control"
#define Exe9700 "IC-9700 Control.exe"
#define GroupName "IC-7760 and IC-9700 Control"
#define OldGroup "{autoprograms}\IC7760 Control"

[Setup]
; same AppId as before: installing this upgrades the earlier IC7760 Control
AppId={{6F0B7C4E-2D1A-4A7B-9C55-7760A11C0DE1}
AppName=IC7760 Control and IC-9700 Control
AppVersion={#AppVersion}
AppVerName=IC7760 Control {#AppVersion} and IC-9700 Control {#Version9700}
AppPublisher=icomctl
DefaultDirName={autopf}\{#AppName}
; Start menu folder names both radios (another program called "IC-7760 Control" exists);
; don't reuse the folder an earlier version used
DefaultGroupName={#GroupName}
UsePreviousGroup=no
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName=IC7760 Control and IC-9700 Control
OutputDir=..\dist\installer
OutputBaseFilename=IC7760-IC9700-Control-Setup-{#AppVersion}
SetupIconFile=icon.ico
LicenseFile=..\LICENSE
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
; per-user install by default (no admin prompt); user can choose all-users
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesInstallIn64BitMode=x64compatible

[Types]
Name: "both"; Description: "Both programs"
Name: "custom"; Description: "Choose"; Flags: iscustom

[Components]
Name: "ic7760"; Description: "IC7760 Control {#AppVersion} (Icom IC-7760)"; Types: both custom
Name: "ic9700"; Description: "IC-9700 Control {#Version9700} (Icom IC-9700)"; Types: both custom

[Tasks]
Name: "desktopicon"; Description: "Desktop shortcut for IC7760 Control"; GroupDescription: "Additional shortcuts:"; Components: ic7760
Name: "desktopicon9700"; Description: "Desktop shortcut for IC-9700 Control"; GroupDescription: "Additional shortcuts:"; Components: ic9700

[InstallDelete]
; shortcuts earlier versions put in the old "IC7760 Control" Start menu folder (only ours,
; by name); the folder itself goes only if nothing else is left in it
Type: files; Name: "{#OldGroup}\IC7760 Control.lnk"
Type: files; Name: "{#OldGroup}\IC7760 Control (demo - no radio).lnk"
Type: files; Name: "{#OldGroup}\IC-9700 Control.lnk"
Type: files; Name: "{#OldGroup}\IC-9700 Control (demo - no radio).lnk"
Type: files; Name: "{#OldGroup}\Uninstall IC7760 Control.lnk"
Type: files; Name: "{#OldGroup}\Uninstall.lnk"
Type: dirifempty; Name: "{#OldGroup}"
; 0.9.0's IC-9700 desktop shortcut started IC7760 Control.exe --radio IC-9700
Type: files; Name: "{autodesktop}\IC-9700 Control.lnk"

[Files]
Source: "..\dist\{#AppName}\*"; DestDir: "{app}"; Components: ic7760; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\dist\{#Name9700}\*"; DestDir: "{app}\{#Name9700}"; Components: ic9700; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"; Components: ic7760
Name: "{group}\{#AppName} (demo - no radio)"; Filename: "{app}\{#AppExe}"; Parameters: "--demo"; Components: ic7760
Name: "{group}\{#Name9700}"; Filename: "{app}\{#Name9700}\{#Exe9700}"; Components: ic9700
Name: "{group}\{#Name9700} (demo - no radio)"; Filename: "{app}\{#Name9700}\{#Exe9700}"; Parameters: "--demo"; Components: ic9700
Name: "{group}\Uninstall"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon
Name: "{autodesktop}\{#Name9700}"; Filename: "{app}\{#Name9700}\{#Exe9700}"; Tasks: desktopicon9700

[Run]
Filename: "{app}\{#AppExe}"; Description: "Start IC7760 Control"; Components: ic7760; Flags: nowait postinstall skipifsilent unchecked
Filename: "{app}\{#Name9700}\{#Exe9700}"; Description: "Start IC-9700 Control"; Components: ic9700; Flags: nowait postinstall skipifsilent unchecked

; Inno Setup script - builds "IC7760-Control-Setup-<version>.exe" from the PyInstaller output.
; Run via packaging\build.ps1 (it passes the version), or: ISCC /DAppVersion=0.2.0 packaging\installer.iss

#ifndef AppVersion
  #define AppVersion "0.2.0"
#endif
#define AppName "IC7760 Control"
#define AppExe "IC7760 Control.exe"

[Setup]
AppId={{6F0B7C4E-2D1A-4A7B-9C55-7760A11C0DE1}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=icomctl
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
UninstallDisplayIcon={app}\{#AppExe}
OutputDir=..\dist\installer
OutputBaseFilename=IC7760-Control-Setup-{#AppVersion}
SetupIconFile=icon.ico
LicenseFile=..\LICENSE
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
; per-user install by default (no admin prompt); user can choose all-users
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesInstallIn64BitMode=x64compatible

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut for the IC-7760"; GroupDescription: "Additional shortcuts:"
Name: "desktopicon9700"; Description: "Create a desktop shortcut for the IC-&9700"; GroupDescription: "Additional shortcuts:"; Flags: unchecked

[Files]
Source: "..\dist\{#AppName}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
; one program, one window per radio: --radio picks which radio a window controls
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"; Parameters: "--radio IC-7760"
Name: "{group}\IC-9700 Control"; Filename: "{app}\{#AppExe}"; Parameters: "--radio IC-9700"
Name: "{group}\{#AppName} (demo - no radio)"; Filename: "{app}\{#AppExe}"; Parameters: "--radio IC-7760 --demo"
Name: "{group}\IC-9700 Control (demo - no radio)"; Filename: "{app}\{#AppExe}"; Parameters: "--radio IC-9700 --demo"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Parameters: "--radio IC-7760"; Tasks: desktopicon
Name: "{autodesktop}\IC-9700 Control"; Filename: "{app}\{#AppExe}"; Parameters: "--radio IC-9700"; Tasks: desktopicon9700

[Run]
Filename: "{app}\{#AppExe}"; Description: "Launch {#AppName}"; Flags: nowait postinstall skipifsilent

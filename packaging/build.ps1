# Builds the standalone program (dist\IC7760 Control\) and, if Inno Setup 6 is installed,
# the installer (dist\installer\IC7760-Control-Setup-<version>.exe).
# Run from the project folder:  powershell -ExecutionPolicy Bypass -File packaging\build.ps1
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$py = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
    python -m venv .venv
    & $py -m pip install -r requirements.txt pyinstaller
}
$version = (& $py -c "import icomctl; print(icomctl.__version__)").Trim()
Write-Host "Building IC7760 Control $version"

& $py -m PyInstaller --noconfirm --clean --windowed `
    --name "IC7760 Control" `
    --icon packaging\icon.ico `
    --add-data "icomctl\resources;icomctl\resources" `
    --add-data "LICENSE;." `
    --exclude-module tkinter --exclude-module pytest `
    --collect-all sounddevice --collect-all _sounddevice_data `
    --hidden-import keyring.backends.Windows --hidden-import keyring.backends.macOS `
    --hidden-import keyring.backends.SecretService `
    --distpath dist --workpath build `
    packaging\launcher.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }
Write-Host "Program folder: dist\IC7760 Control\IC7760 Control.exe"

$iscc = @("$env:ProgramFiles\Inno Setup 6\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
          "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if ($iscc) {
    & $iscc "/DAppVersion=$version" packaging\installer.iss
    if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed" }
    Write-Host "Installer: dist\installer\IC7760-Control-Setup-$version.exe"
} else {
    Write-Host "Inno Setup 6 not found - skipped the installer. Install it with: winget install JRSoftware.InnoSetup"
}

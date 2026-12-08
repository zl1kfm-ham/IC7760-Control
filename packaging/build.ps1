# Builds both standalone programs - dist\IC7760 Control\ and dist\IC-9700 Control\ - and, if
# Inno Setup 6 is installed, one installer with both
# (dist\installer\IC7760-IC9700-Control-Setup-<version>.exe).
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
$version9700 = (& $py -c "import ic9700ctl; print(ic9700ctl.__version__)").Trim()

function Build-Program($name, $package, $launcher) {
    Write-Host "Building $name"
    & $py -m PyInstaller --noconfirm --clean --windowed `
        --name $name `
        --icon packaging\icon.ico `
        --add-data "$package\resources;$package\resources" `
        --add-data "LICENSE;." `
        --exclude-module tkinter --exclude-module pytest `
        --collect-all sounddevice --collect-all _sounddevice_data `
        --hidden-import keyring.backends.Windows --hidden-import keyring.backends.macOS `
        --hidden-import keyring.backends.SecretService `
        --distpath dist --workpath build `
        $launcher
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed for $name" }
    Write-Host "Program folder: dist\$name\$name.exe"
}

Build-Program "IC7760 Control" "icomctl" "packaging\launcher.py"
Build-Program "IC-9700 Control" "ic9700ctl" "packaging\launcher9700.py"

$iscc = @("$env:ProgramFiles\Inno Setup 6\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
          "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if ($iscc) {
    & $iscc "/DAppVersion=$version" "/DVersion9700=$version9700" packaging\installer.iss
    if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed" }
    Write-Host "Installer: dist\installer\IC7760-IC9700-Control-Setup-$version.exe"
} else {
    Write-Host "Inno Setup 6 not found - skipped the installer. Install it with: winget install JRSoftware.InnoSetup"
}

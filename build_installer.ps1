$ErrorActionPreference = "Stop"

$ProjectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ProjectDir

# Clean old build and dist folders
if (Test-Path "build") { Remove-Item "build" -Recurse -Force }
if (Test-Path "dist") { Remove-Item "dist" -Recurse -Force }

# Build PyInstaller onedir windowed bundle
python -m PyInstaller `
    --noconfirm `
    --clean `
    --onedir `
    --windowed `
    --name JobScout `
    --icon assets/jobscout.ico `
    --collect-data customtkinter `
    --exclude-module matplotlib `
    --exclude-module numpy `
    --exclude-module pandas `
    app.py

if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller build failed with exit code $LASTEXITCODE"
}

$ExePath = Join-Path $ProjectDir "dist\JobScout\JobScout.exe"
if (-not (Test-Path $ExePath)) {
    throw "Expected executable not found: $ExePath"
}
Write-Output "Verified: $ExePath"

# Locate Inno Setup 6 compiler
$Iscc = (Get-Command ISCC.exe -ErrorAction SilentlyContinue).Source
if (-not $Iscc) {
    $Candidates = @(
        "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
        "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
        "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
    )
    $Iscc = $Candidates | Where-Object { Test-Path $_ } | Select-Object -First 1
}

if ($Iscc) {
    $IssPath = Join-Path $ProjectDir "installer\jobscout.iss"
    Write-Output "Compiling installer with $Iscc ..."
    & $Iscc $IssPath
    if ($LASTEXITCODE -ne 0) {
        throw "ISCC compilation failed with exit code $LASTEXITCODE"
    }
    $SetupPath = Join-Path $ProjectDir "installer\output\JobScout_Setup.exe"
    if (Test-Path $SetupPath) {
        $Hash = (Get-FileHash -Path $SetupPath -Algorithm SHA256).Hash
        Write-Output "Installer: $SetupPath"
        Write-Output "SHA256: $Hash"
    }
} else {
    Write-Warning "ISCC.exe not found; skipping Inno Setup compilation."
}

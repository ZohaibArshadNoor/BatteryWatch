$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$Python = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) {
    throw "Virtual environment Python not found at $Python"
}

$running = Get-Process -Name "BatteryWatch" -ErrorAction SilentlyContinue
if ($running) {
    throw "BatteryWatch.exe is currently running (PID $($running.Id -join ', ')). Exit it from the tray icon first before rebuilding."
}

Write-Host "Running full test suite before packaging..."
& $Python -m pytest -q
if ($LASTEXITCODE -ne 0) {
    throw "Pytest failed with exit code $LASTEXITCODE"
}

# Build outside OneDrive in %TEMP% to avoid OneDrive ReparsePoint/ReadOnly locks during PyInstaller cleanup.
$StageRoot = Join-Path $env:TEMP ("BatteryWatch_pyi_" + [guid]::NewGuid().ToString("N").Substring(0, 8))
$StageDist = Join-Path $StageRoot "dist"
$StageWork = Join-Path $StageRoot "work"
$StageSpec = Join-Path $StageRoot "spec"

try {
    Write-Host "Building BatteryWatch (--onedir --windowed) with PyInstaller..."
    & $Python -m PyInstaller `
        --noconfirm `
        --clean `
        --onedir `
        --windowed `
        --name BatteryWatch `
        --distpath $StageDist `
        --workpath $StageWork `
        --specpath $StageSpec `
        --paths $Root `
        --hidden-import win32timezone `
        --hidden-import win32com `
        --hidden-import win32com.client `
        --hidden-import pythoncom `
        --hidden-import pywintypes `
        --hidden-import wmi `
        --hidden-import sqlite3 `
        --hidden-import PySide6.QtNetwork `
        app/main.py
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller failed with exit code $LASTEXITCODE"
    }

    $TargetDist = Join-Path $Root "dist"
    $TargetAppDir = Join-Path $TargetDist "BatteryWatch"
    New-Item -ItemType Directory -Path $TargetDist -Force | Out-Null

    if (Test-Path $TargetAppDir) {
        # Clear OneDrive ReadOnly attributes and remove cleanly via robocopy mirror into target
        & robocopy (Join-Path $StageDist "BatteryWatch") $TargetAppDir /MIR /R:2 /W:1 /NFL /NDL /NJH /NJS /NP | Out-Null
        if ($LASTEXITCODE -gt 7) {
            throw "Failed to sync built bundle into $TargetAppDir (robocopy exit code $LASTEXITCODE)"
        }
    } else {
        Copy-Item -Path (Join-Path $StageDist "BatteryWatch") -Destination $TargetAppDir -Recurse -Force
    }
}
finally {
    Remove-Item -Path $StageRoot -Recurse -Force -ErrorAction SilentlyContinue
}

$ExePath = Join-Path $Root "dist\BatteryWatch\BatteryWatch.exe"
if (-not (Test-Path $ExePath)) {
    throw "Build failed: $ExePath not found"
}

Write-Host "Build succeeded: $ExePath"

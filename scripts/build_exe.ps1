$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$Python = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) {
    throw "Virtual environment Python not found at $Python"
}

Write-Host "Running full test suite before packaging..."
& $Python -m pytest -q
if ($LASTEXITCODE -ne 0) {
    throw "Pytest failed with exit code $LASTEXITCODE"
}

Write-Host "Building BatteryWatch (--onedir --windowed) with PyInstaller..."
& $Python -m PyInstaller `
    --noconfirm `
    --clean `
    --onedir `
    --windowed `
    --name BatteryWatch `
    --specpath (Join-Path $Root "build") `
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

$ExePath = Join-Path $Root "dist\BatteryWatch\BatteryWatch.exe"
if (-not (Test-Path $ExePath)) {
    throw "Build failed: $ExePath not found"
}

Write-Host "Build succeeded: $ExePath"

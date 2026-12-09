# Đóng gói CO2Launcher.exe trên Windows bằng PyInstaller (từ gốc repo).
# Yêu cầu: đã cài pyinstaller trong .venv (ví dụ: .venv\Scripts\python -m pip install pyinstaller)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $RepoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) {
    $Python = "python"
}

& $Python -m PyInstaller --version | Out-Null
Push-Location $RepoRoot
try {
    & $Python -m PyInstaller --clean --noconfirm `
        --distpath (Join-Path $PSScriptRoot "dist") `
        --workpath (Join-Path $PSScriptRoot "build") `
        (Join-Path $PSScriptRoot "co2_launcher.spec")
    Write-Host "Đã đóng gói xong: $(Join-Path $PSScriptRoot 'dist\CO2Launcher.exe')"
}
finally {
    Pop-Location
}

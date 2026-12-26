$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot
$buildPython = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $buildPython)) { $buildPython = "python" }

if (-not (Test-Path -LiteralPath "assets\aims.ico")) {
  & $buildPython tools/generate_icon.py
  if ($LASTEXITCODE -ne 0) { throw "Icon generation failed." }
}

& $buildPython -m PyInstaller --noconfirm --clean AimsUsageWidget.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed." }
Write-Host "Built: $PSScriptRoot\dist\AIMS-Island.exe"

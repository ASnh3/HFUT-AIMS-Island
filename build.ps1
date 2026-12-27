$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot
$buildPython = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $buildPython)) { $buildPython = "python" }

if (-not (Test-Path -LiteralPath "assets\aims.ico") -or -not (Test-Path -LiteralPath "assets\aims.png")) {
  & $buildPython tools/generate_icon.py
  if ($LASTEXITCODE -ne 0) { throw "Icon generation failed." }
}

$metadata = Get-Content -LiteralPath "aims_usage\__init__.py" -Raw -Encoding UTF8
if ($metadata -notmatch '(?m)^__version__\s*=\s*["''](\d+\.\d+\.\d+)["'']\s*$') {
  throw "Expected a major.minor.patch version in aims_usage/__init__.py."
}
$archiveRoot = "HFUT-AIMS-Island-$($Matches[1])"
$sourceZip = Join-Path $PSScriptRoot "dist\$archiveRoot-source.zip"

# Only reviewed project files belong in the source release, even in a local data directory.
$sourceFiles = @(
  ".gitignore", "AimsUsageWidget.spec", "build.ps1", "LICENSE", "main.py", "README.md",
  "requirements.txt", "requirements-build.txt", "run.bat",
  "aims_usage/__init__.py", "aims_usage/account_ui.py", "aims_usage/client.py",
  "aims_usage/dynamic_island.py", "aims_usage/platform_config.py", "aims_usage/proxy.py",
  "aims_usage/security.py", "aims_usage/storage.py", "aims_usage/sync_status.py",
  "aims_usage/ui.py", "aims_usage/usage.py", "aims_usage/web_session.py", "aims_usage/wpf_island.py",
  "assets/aims.ico", "assets/aims.png", "docs/preview.png", "tools/generate_icon.py",
  "tests/__init__.py", "tests/test_account_usage.py", "tests/test_core.py"
)
foreach ($file in $sourceFiles) {
  if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { throw "Missing source file: $file" }
}

& $buildPython -m PyInstaller --noconfirm --clean AimsUsageWidget.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed." }
Write-Host "Built: $PSScriptRoot\dist\AIMS-Island.exe"

Add-Type -AssemblyName System.IO.Compression, System.IO.Compression.FileSystem
$tempZip = "$sourceZip.$([Guid]::NewGuid()).tmp"
try {
  $archive = [IO.Compression.ZipFile]::Open($tempZip, [IO.Compression.ZipArchiveMode]::Create)
  try {
    foreach ($file in $sourceFiles) {
      [void][IO.Compression.ZipFileExtensions]::CreateEntryFromFile(
        $archive, (Join-Path $PSScriptRoot $file), "$archiveRoot/$file"
      )
    }
  } finally {
    $archive.Dispose()
  }
  Move-Item -LiteralPath $tempZip -Destination $sourceZip -Force
} finally {
  if (Test-Path -LiteralPath $tempZip) { Remove-Item -LiteralPath $tempZip }
}
Write-Host "Built: $sourceZip"

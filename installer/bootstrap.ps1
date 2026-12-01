# Family Ultra Tracker one-line installer for Windows, served by the family sheet (?a=win).
# Usage: $env:FUT_INVITE='FUT1....'; irm '<web app url>?a=win' | iex
# ASCII only on purpose (Windows PowerShell 5.1 may decode the download as Latin-1).
# Runs inside a script block and never calls exit, so the user's terminal stays open.
& {
  $ErrorActionPreference = 'Stop'
  Write-Host 'Family Ultra Tracker __FUT_VERSION__ - preparing installer...'
  $b64 = '__FUT_BUNDLE_B64__'
  $dir = Join-Path ([IO.Path]::GetTempPath()) ('fut-install-' + [Guid]::NewGuid().ToString('N'))
  New-Item -ItemType Directory -Path $dir | Out-Null
  try {
    $zip = Join-Path $dir 'bundle.zip'
    [IO.File]::WriteAllBytes($zip, [Convert]::FromBase64String($b64))
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [IO.Compression.ZipFile]::ExtractToDirectory($zip, (Join-Path $dir 'src'))
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $dir 'src\install.ps1')
  } catch {
    Write-Host ('Installer failed: ' + $_) -ForegroundColor Red
  } finally {
    Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue
    Remove-Item Env:FUT_INVITE -ErrorAction SilentlyContinue
  }
}

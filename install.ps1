<#
.SYNOPSIS
  Install Family Ultra Tracker on Windows.
.EXAMPLE
  双击 安装.cmd                                   # 粘贴车主发来的邀请码即可
  .\install.ps1 -Invite FUT1.xxxx                 # 同上，命令行方式
  .\install.ps1 -Member 张三 -Endpoint https://script.google.com/macros/s/XXX/exec   # 旧方式：再输入密钥
  .\install.ps1 -NoQuota                          # 本机不读取官方额度（默认装了 agy 的电脑都会帮忙上报）
#>
param(
  [string]$Invite,
  [string]$Member,
  [string]$Endpoint,
  [switch]$Owner,
  [string]$Device,
  [string]$HarnessDir,
  [switch]$NoSchedule,
  [switch]$NoQuota,
  [switch]$NoStatusline,
  [switch]$NoPythonInstall
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONIOENCODING = 'utf-8'
if ($env:FUT_NO_SCHEDULE) { $NoSchedule = $true }
if ($env:FUT_NO_PYTHON_INSTALL) { $NoPythonInstall = $true }

function Find-RealPython {
  $candidates = @(@('py', '-3'), @('python'), @('python3'))
  foreach ($c in $candidates) {
    if (-not (Get-Command $c[0] -ErrorAction SilentlyContinue)) { continue }
    $extra = @($c | Select-Object -Skip 1)
    try {
      $out = & $c[0] @extra -c "import sys;print(sys.executable);print(sys.version_info>=(3,8))" 2>$null
    } catch { continue }
    if ($LASTEXITCODE -ne 0 -or -not $out) { continue }
    $exe = "$($out[0])".Trim()
    if ($exe -match '\\WindowsApps\\') { continue }   # Microsoft Store placeholder
    if ("$($out[1])".Trim() -ne 'True') { continue }
    return $exe
  }
  # freshly installed per-user Python that is not on this window's PATH yet
  $local = Get-ChildItem -Path (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python3*\python.exe') -ErrorAction SilentlyContinue |
    Sort-Object FullName -Descending | Select-Object -First 1
  if ($local) { return $local.FullName }
  return $null
}

function Install-Python {
  if (-not (Get-Command winget -ErrorAction SilentlyContinue)) { return $false }
  Write-Host '没有找到 Python，正在自动安装（只装给当前用户，大约 1-3 分钟）……' -ForegroundColor Cyan
  Write-Host '如果弹出“是否允许此应用对你的设备进行更改”，请点“是”。'
  & winget install -e --id Python.Python.3.12 --scope user --silent `
      --accept-package-agreements --accept-source-agreements --disable-interactivity | Out-Host
  $env:Path = [Environment]::GetEnvironmentVariable('Path', 'User') + ';' + [Environment]::GetEnvironmentVariable('Path', 'Machine')
  return $true
}

$python = Find-RealPython
if (-not $python -and -not $NoPythonInstall) {
  if (Install-Python) { $python = Find-RealPython }
}
if (-not $python) {
  Write-Host '没有找到可用的 Python 3.8+，自动安装也没有成功。' -ForegroundColor Red
  Write-Host '请从 https://www.python.org/downloads/ 下载安装（安装时勾选 "Add python.exe to PATH"），然后重新运行安装。'
  exit 1
}
Write-Host "使用 Python：$python"

$fut = Join-Path $PSScriptRoot 'plugin\scripts\fut.py'
if (-not $Invite -and $env:FUT_INVITE) { $Invite = $env:FUT_INVITE }
if (-not $Invite -and -not $Member -and -not $Endpoint) {
  $Invite = Read-Host '请粘贴车主发给你的邀请码（FUT1. 开头），然后按回车'
}

if ($Invite) {
  $secret = $Invite.Trim()
  $cmd = @($fut, 'install', '--invite-stdin', '--pretty')
} else {
  if (-not $Member)   { $Member = Read-Host '成员名（和车主表格里的名字一模一样）' }
  if (-not $Endpoint) { $Endpoint = Read-Host '接口地址（https://script.google.com/macros/s/.../exec）' }
  $secure = Read-Host '密钥（输入时不显示）' -AsSecureString
  $secret = [Runtime.InteropServices.Marshal]::PtrToStringBSTR([Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure))
  if (-not $Member -or -not $Endpoint -or -not $secret) { Write-Host '成员名、接口地址、密钥都不能为空' -ForegroundColor Red; exit 1 }
  $cmd = @($fut, 'install', '--member', $Member, '--endpoint', $Endpoint, '--key-stdin', '--pretty')
}
if ($Owner)      { $cmd += '--owner' }
if ($Device)     { $cmd += @('--device', $Device) }
if ($HarnessDir) { $cmd += @('--harness-dir', $HarnessDir) }
if ($NoSchedule) { $cmd += '--no-schedule' }
if ($NoQuota)    { $cmd += '--no-quota' }
if ($NoStatusline) { $cmd += '--no-statusline' }

Write-Host '正在安装插件并自检……'
# Pipe without a BOM: on a UTF-8 console (code page 65001) PowerShell would otherwise prepend one.
$OutputEncoding = New-Object System.Text.UTF8Encoding $false
$secret | & $python @cmd
$code = $LASTEXITCODE
$secret = $null
Write-Host ''
if ($code -eq 0) {
  Write-Host '安装完成！请重新打开 Antigravity，用它聊一句，几分钟后车主的表格里就能看到你的数据。' -ForegroundColor Green
} else {
  Write-Host '安装没有完成，请把上面的内容截图发给车主。' -ForegroundColor Red
}
exit $code

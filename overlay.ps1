# SJDDADADAD 悬浮窗开关
# 用法：
#   pwsh -File overlay.ps1 stop      关闭
#   pwsh -File overlay.ps1 start     启动
#   pwsh -File overlay.ps1 restart   重启
#   pwsh -File overlay.ps1 status    查看

param(
    [ValidateSet('start', 'stop', 'restart', 'status')]
    [string]$Action = 'status'
)

$ErrorActionPreference = 'SilentlyContinue'
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$Pyw  = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python310\pythonw.exe'
if (-not (Test-Path $Pyw)) { $Pyw = 'pythonw' }

function Get-OverlayProcs {
    Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' or Name='python.exe'" |
        Where-Object { $_.CommandLine -like '*overlay.py*' }
}

function Stop-Overlay {
    $procs = Get-OverlayProcs
    if (-not $procs) {
        Write-Host '  悬浮窗未在运行'
        return $false
    }
    foreach ($p in $procs) {
        Write-Host "  关闭 PID $($p.ProcessId)"
        Stop-Process -Id $p.ProcessId -Force
    }
    Stop-Process -Id 0                             # 让调用方拿到非零退出码
    return $true
}

function Start-Overlay {
    if (Get-OverlayProcs) {
        Write-Host '  已经在运行，跳过'
        return
    }
    Start-Process -FilePath $Pyw `
        -ArgumentList '-X', 'utf8', 'overlay.py' `
        -WorkingDirectory $Here -WindowStyle Hidden
    Start-Sleep -Seconds 3
    $p = Get-OverlayProcs
    if ($p) { Write-Host "  已启动 PID $($p.ProcessId)" }
    else    { Write-Host '  启动失败' }
}

switch ($Action) {
    'start'   { Write-Host '启动 SJDDADADAD 悬浮窗...'; Start-Overlay }
    'stop'    { Write-Host '关闭 SJDDADADAD 悬浮窗...'; Stop-Overlay }
    'restart' { Write-Host '重启...'; Stop-Overlay 1>$null; Start-Sleep 1; Start-Overlay }
    'status'  {
        $p = Get-OverlayProcs
        if ($p) { Write-Host "  运行中  PID $($p.ProcessId)" }
        else    { Write-Host '  未运行' }
    }
}

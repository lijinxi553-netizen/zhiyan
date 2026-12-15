#Requires -Version 5.1
<# 停止后台运行的服务（只结束项目自己的 python 进程）。用法：双击 停止.bat #>
$ErrorActionPreference = 'Continue'
$root = Split-Path -Parent $PSScriptRoot
$dataDir = Join-Path $root 'backend\data'
$projectName = Split-Path -Leaf $root
$pathHasher = [System.Security.Cryptography.SHA256]::Create()
try { $projectId = ([BitConverter]::ToString($pathHasher.ComputeHash([Text.Encoding]::UTF8.GetBytes([IO.Path]::GetFullPath($root).ToLowerInvariant())))).Replace('-', '').ToLowerInvariant().Substring(0,16) } finally { $pathHasher.Dispose() }
$stopped = 0

$ports = 8000..8020
$infoFile = Join-Path $dataDir 'server-info.json'
if (Test-Path -LiteralPath $infoFile) {
    try {
        $info = Get-Content -LiteralPath $infoFile -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($info.port) { $ports = @([int]$info.port) + $ports }
    } catch { }
}

# Prefer the saved PID, verified against this exact project's health and executable.
try {
    if ($info -and $info.pid -and $info.port) {
        $h = Invoke-RestMethod -Uri "http://127.0.0.1:$($info.port)/api/health" -TimeoutSec 3
        $proc = Get-Process -Id $info.pid -ErrorAction Stop
        $expected = @((Join-Path $root 'runtime\python\python.exe'), (Join-Path $root '.venv\Scripts\python.exe'))
        if ($h.ok -and $h.project_id -eq $projectId -and $proc.Path -in $expected) {
            Stop-Process -Id $proc.Id -Force -ErrorAction Stop
            Write-Host 'Stopped this project. QQ login is preserved.'
            return
        }
    }
} catch { }
foreach ($p in ($ports | Select-Object -Unique)) {
    $owners = @(Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique)
    if (-not $owners.Count) { continue }
    try {
        $health = Invoke-RestMethod -Uri "http://127.0.0.1:$p/api/health" -TimeoutSec 3
        if (-not $health.ok -or -not (($health.project_id -eq $projectId) -or (-not $health.project_id -and $health.project -eq $projectName))) { continue }
    } catch { continue }
    foreach ($owner in $owners) {
        try {
            $proc = Get-Process -Id $owner -ErrorAction Stop
            if ($proc.ProcessName -notlike 'python*') { continue }
            Stop-Process -Id $owner -Force
            Write-Host "已停止端口 $p 上的服务（PID $owner）" -ForegroundColor Yellow
            $stopped++
        } catch { }
    }
}

if ($stopped -eq 0) { Write-Host '没有发现正在运行的服务。' -ForegroundColor Green }
else { Write-Host "已停止 $stopped 个服务，数据已保存。`n" -ForegroundColor Green }
Start-Sleep -Milliseconds 600

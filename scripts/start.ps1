#Requires -Version 5.1
<#
  一键启动（电脑 + 手机局域网都能用）
  - 自动补齐 .venv / 依赖 / 前端构建
  - 服务监听 0.0.0.0，手机可用同一 WiFi 访问
  - 自动选择空闲端口（8000 起），已在运行则直接打开页面
  - 日志：backend\data\server-start.log / server-start.err.log
  用法：powershell -NoProfile -ExecutionPolicy Bypass -File scripts\start.ps1 [-Port 8000] [-NoBrowser] [-Restart] [-Rebuild]
#>
[CmdletBinding()]
param(
    [int]$Port = 8000,
    [string]$BindAddress = '0.0.0.0',
    [switch]$NoBrowser,
    [switch]$Restart,      # 结束该端口上已有的服务后重新启动
    [switch]$Rebuild,      # 重新构建前端后再启动
    [switch]$Silent        # 静默：不弹窗、不输出（自启/看门狗）
)

$ErrorActionPreference = 'Stop'
# 兼容处理：若环境里同时存在大小写不同的同名变量（如 HTTPS_PROXY / https_proxy），
# PowerShell 5.1 枚举 Env: 会抛“已添加项”异常，导致 Start-Process 失败。
try {
    Get-ChildItem Env: -ErrorAction Stop | Out-Null
} catch {
    foreach ($proxyName in @('http_proxy', 'https_proxy', 'no_proxy', 'all_proxy')) {
        Remove-Item -LiteralPath "Env:$proxyName" -ErrorAction SilentlyContinue
    }
}
$root = Split-Path -Parent $PSScriptRoot
$env:PATH = (Join-Path $root 'runtime\node') + ';' + (Join-Path $root 'runtime\codex') + ';' + (Join-Path $env:ProgramFiles 'Docker\Docker\resources\bin') + ';' + $env:PATH
$backend = Join-Path $root 'backend'
$dataDir = Join-Path $backend 'data'
$runtimePython = Join-Path $root 'runtime\python\python.exe'
$venvPython = Join-Path $root '.venv\Scripts\python.exe'
# 便携版优先用自带运行时；开发机用 .venv
$projectPython = if (Test-Path -LiteralPath $runtimePython) { $runtimePython } elseif (Test-Path -LiteralPath $venvPython) { $venvPython } else { $null }
$distIndex = Join-Path $root 'frontend\dist\index.html'
$projectName = Split-Path -Leaf $root
$pathHasher = [System.Security.Cryptography.SHA256]::Create()
try { $projectId = ([BitConverter]::ToString($pathHasher.ComputeHash([Text.Encoding]::UTF8.GetBytes([IO.Path]::GetFullPath($root).ToLowerInvariant())))).Replace('-', '').ToLowerInvariant().Substring(0,16) } finally { $pathHasher.Dispose() }

function Say($text, $color = 'Gray') { Write-Host $text -ForegroundColor $color }

function Test-Health {
    param([int]$p)
    try {
        $r = Invoke-WebRequest -Uri "http://127.0.0.1:$p/api/health" -UseBasicParsing -TimeoutSec 3
        $health = $r.Content | ConvertFrom-Json
        return ($r.StatusCode -eq 200 -and $health.ok -and (($health.project_id -eq $projectId) -or (-not $health.project_id -and $health.project -eq $projectName)))
    } catch { return $false }
}

function Get-FreePort {
    param([int]$start)
    for ($p = $start; $p -lt $start + 20; $p++) {
        $probe = $null
        try {
            $probe = New-Object Net.Sockets.TcpListener([Net.IPAddress]::Any, $p)
            $probe.Start()
            return $p
        } catch [Net.Sockets.SocketException] {
            if ($_.Exception.SocketErrorCode -eq [Net.Sockets.SocketError]::AccessDenied) { throw 'Windows denied network access. Run the extracted package in a normal Windows session.' }
        } finally { if ($probe) { $probe.Stop() } }
    }
    throw "端口 $start 到 $($start + 19) 都被占用了，请先关掉其他程序再试。"
}

function Get-LanAddresses {
    # 只保留手机能连上的真实网卡地址，过滤 Docker / Hyper-V / VPN / TUN 等虚拟网卡
    $virtual = 'vEthernet|VMware|VirtualBox|Hyper-V|Loopback|WSL|Tailscale|ZeroTier|Clash|TAP-|TUN|Wintun|utun|Radmin|Npcap|Bluetooth|Docker|VPN'
    try {
        $list = @()
        foreach ($ip in (Get-NetIPAddress -AddressFamily IPv4 -ErrorAction Stop | Where-Object {
                    $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' -and $_.PrefixOrigin -ne 'WellKnown' } |
                Sort-Object -Property InterfaceMetric, SkipAsSource)) {
            $adapter = Get-NetAdapter -InterfaceIndex $ip.InterfaceIndex -ErrorAction SilentlyContinue
            if (-not $adapter -or $adapter.Status -ne 'Up') { continue }
            if ($adapter.InterfaceDescription -match $virtual) { continue }
            if ($list -notcontains $ip.IPAddress) { $list += $ip.IPAddress }
        }
        return $list
    } catch { return @() }
}

# ---------- 单实例 ----------
$mutex = New-Object System.Threading.Mutex($false, "Local\ZhiyanLauncher-$projectId")
$hasLock = $false
try { $hasLock = $mutex.WaitOne(120000) } catch [System.Threading.AbandonedMutexException] { $hasLock = $true }
if (-not $hasLock) { Say '项目正在启动中，请稍等几秒再点一次。' 'Yellow'; exit 0 }

try {
    New-Item -ItemType Directory -Force -Path $dataDir | Out-Null

    # ---------- 环境自检 ----------
    if (-not $projectPython -or -not (Test-Path -LiteralPath $distIndex)) {
        Say '首次运行，正在准备运行环境（只需一次）…' 'Cyan'
        & (Join-Path $PSScriptRoot 'bootstrap.ps1')
        if ($LASTEXITCODE -ne 0) { throw '环境准备没有完成，请查看上面的提示。' }
        $projectPython = if (Test-Path -LiteralPath $runtimePython) { $runtimePython } elseif (Test-Path -LiteralPath $venvPython) { $venvPython } else { $null }
        if (-not $projectPython) { throw 'Python 环境尚未准备好，请运行准备环境.bat。' }
    }
    if ($Rebuild) {
        Say '重新构建前端…' 'Cyan'
        & (Join-Path $PSScriptRoot 'bootstrap.ps1') -Force -SkipFrontend:$false
    }

    # ---------- 已经在运行？ ----------
    $runningPort = $null
    try { $listening = @([Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners() | Select-Object -ExpandProperty Port -Unique) } catch { $listening = @($Port..($Port + 19)) }
    $candidatePorts = @($Port) + (($Port + 1)..($Port + 19))
    $infoPath = Join-Path $dataDir 'server-info.json'
    if (Test-Path -LiteralPath $infoPath) {
        try { $savedInfo = Get-Content -LiteralPath $infoPath -Raw -Encoding UTF8 | ConvertFrom-Json; if ($savedInfo.port) { $candidatePorts = @([int]$savedInfo.port) + $candidatePorts } } catch { }
    }
    foreach ($p in ($candidatePorts | Select-Object -Unique)) {
        if ($listening -notcontains $p) { continue }
        if (Test-Health -p $p) { $runningPort = $p; break }
    }
    if ($runningPort -and -not $Restart) {
        Say "服务已经在运行：http://127.0.0.1:$runningPort/app/" 'Green'
        try { & (Join-Path $PSScriptRoot 'shortcut.ps1') } catch { }
        if (-not $NoBrowser -and -not $Silent) { Start-Process "http://127.0.0.1:$runningPort/app/?connect=1" }
        $infoPath = Join-Path $dataDir 'server-info.json'
        if (Test-Path -LiteralPath $infoPath) {
            $lan = Get-LanAddresses
            foreach ($ip in $lan) { Say "手机（同一 WiFi）：http://$($ip):$runningPort/app/" 'Cyan' }
        }
        exit 0
    }

    if ($Restart) {
        foreach ($p in ($candidatePorts | Select-Object -Unique)) {
            if ($listening -notcontains $p -or -not (Test-Health -p $p)) { continue }
            $owners = @(Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique)
            foreach ($procId in $owners) {
                try {
                    $proc = Get-Process -Id $procId -ErrorAction Stop
                    if ($proc.ProcessName -like 'python*') { Stop-Process -Id $procId -Force; Say "已停止旧服务（PID $procId）" 'Yellow' }
                } catch { }
            }
        }
        Start-Sleep -Milliseconds 800
    }

    # A copied .venv or incomplete extraction should fail here with a useful
    # message, rather than closing the window with a Python import traceback.
    & $projectPython -W ignore::SyntaxWarning -c 'import fastapi, uvicorn, sqlalchemy, PIL, httpx, pandas, openpyxl, jieba, docx, pptx, reportlab, qrcode, multipart' *> $null
    if ($LASTEXITCODE -ne 0) {
        if ($projectPython -eq $runtimePython) { throw '便携版运行文件不完整，请完整重新解压；不要只复制启动.bat。' }
        Say '正在自动补齐运行依赖…' 'Cyan'
        & (Join-Path $PSScriptRoot 'bootstrap.ps1') -SkipFrontend
        if ($LASTEXITCODE -ne 0) { throw '依赖准备未完成，请检查网络后重新运行启动.bat。' }
    }

    # ---------- 选端口并启动 ----------
    $listenPort = Get-FreePort -start $Port
    $stdout = Join-Path $dataDir 'server-start.log'
    $stderr = Join-Path $dataDir 'server-start.err.log'
    Say "正在启动服务：http://127.0.0.1:$listenPort/" 'Cyan'

    $env:ZHIYAN_PROJECT = $projectName
    $server = Start-Process -FilePath $projectPython `
        -ArgumentList @('-m', 'uvicorn', 'app.main:app', '--host', $BindAddress, '--port', $listenPort, '--no-access-log') `
        -WorkingDirectory $backend -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput $stdout -RedirectStandardError $stderr
    Remove-Item Env:\ZHIYAN_PROJECT -ErrorAction SilentlyContinue

    $deadline = [DateTime]::UtcNow.AddSeconds(120)
    while (-not (Test-Health -p $listenPort)) {
        if ($server.HasExited) {
            $tail = ''
            if (Test-Path -LiteralPath $stderr) { $tail = (Get-Content -LiteralPath $stderr -Tail 25 -Encoding UTF8) -join "`n" }
            throw "服务启动失败（退出码 $($server.ExitCode)）。日志：$stderr`n$tail"
        }
        if ([DateTime]::UtcNow -gt $deadline) { throw "服务 120 秒内没有就绪，可能仍在加载模型或数据。请稍后再点一次，或查看日志：$stderr" }
        Start-Sleep -Milliseconds 600
    }

    # ---------- 访问信息 ----------
    $lan = Get-LanAddresses
    $urls = @("http://127.0.0.1:$listenPort/app/")
    foreach ($ip in $lan) { $urls += "http://$($ip):$listenPort/app/" }
    $info = [ordered]@{
        port       = $listenPort
        pid        = $server.Id
        started_at = (Get-Date).ToString('s')
        local_url  = $urls[0]
        lan_urls   = @($urls | Select-Object -Skip 1)
        log        = $stderr
    }
    $info | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $dataDir 'server-info.json') -Encoding UTF8
    @(
        '手机访问（同一个 WiFi 或热点，扫码/输入地址都行）'
        ''
        ($urls | Select-Object -Skip 1 | ForEach-Object { "  $_" })
        ''
        '如果手机打不开：Windows 防火墙允许“专用网络”即可；'
        '也可以打开电脑上的 设置 → 手机访问，用页面里的二维码直接扫。'
        ''
        "本机地址：$($urls[0])"
        "端口：$listenPort    日志：$stderr"
    ) | Set-Content -LiteralPath (Join-Path $dataDir '手机访问.txt') -Encoding UTF8

    Say '' ; Say "桌面访问：$($urls[0])" 'Green'
    foreach ($u in ($urls | Select-Object -Skip 1)) { Say "手机访问：$u" 'Cyan' }
    Say '手机端可在「设置 → 手机与电脑访问」扫码进入，不用手动输口令。' 'DarkGray'

    # ---------- 防火墙（仅在管理员身份下快速放行；Get-NetFirewallRule 太慢，改用 netsh）
    try {
        $isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
        if ($isAdmin) {
            $ruleName = 'ZhiyanLocal'
            $found = & netsh advfirewall firewall show rule name=$ruleName 2>$null | Select-String -SimpleMatch $ruleName
            if (-not $found) {
                & netsh advfirewall firewall add rule name=$ruleName dir=in action=allow protocol=TCP localport=$listenPort profile=private 2>$null | Out-Null
            }
        }
    } catch { }
    try { & (Join-Path $PSScriptRoot 'shortcut.ps1') } catch { }
    if (-not $NoBrowser -and -not $Silent) { Start-Process ($urls[0] + '?connect=1') }
    Say '窗口可以关闭，服务已在后台运行。需要停止请双击「停止.bat」。' 'DarkGray'
    exit 0
}
catch {
    $msg = $_.Exception.Message
    try { Add-Content -LiteralPath (Join-Path $dataDir 'launcher.log') -Value "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') $msg" -Encoding UTF8 } catch { }
    if (-not $Silent) { Say "`n启动没完成：$msg" 'Red' }
    if (-not $NoBrowser -and -not $Silent) {
        try {
            Add-Type -AssemblyName System.Windows.Forms
            [System.Windows.Forms.MessageBox]::Show("$msg`r`n`r`n日志目录：$dataDir", '月玖社群助手', 'OK', 'Warning') | Out-Null
        } catch { }
    }
    exit 1
}
finally {
    if ($hasLock) { try { $mutex.ReleaseMutex() } catch { } }
    if ($mutex) { $mutex.Dispose() }
}

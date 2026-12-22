#Requires -Version 5.1
<#
  一键环境准备（换电脑可直接跑）
  - 找 Python（3.10+）并创建 .venv
  - 安装后端依赖（优先 requirements-core.txt）
  - 构建前端（frontend/dist 不存在时自动 npm install + build）
  - 准备 .env 与数据目录
  - 可选创建桌面快捷方式
  用法：powershell -NoProfile -ExecutionPolicy Bypass -File scripts\bootstrap.ps1
#>
[CmdletBinding()]
param(
    [switch]$Force,          # 强制重装依赖/重装前端包
    [switch]$SkipFrontend,   # 仅准备后端
    [switch]$Shortcut        # 创建桌面快捷方式
)

$ErrorActionPreference = 'Continue'   # 原生程序(npm/pip)会往 stderr 写进度，不能当错误中断
$root = Split-Path -Parent $PSScriptRoot
$venvPython = Join-Path $root '.venv\Scripts\python.exe'
$backend = Join-Path $root 'backend'
$frontend = Join-Path $root 'frontend'

function Step($text) { Write-Host "`n==> $text" -ForegroundColor Cyan }
function Ok($text) { Write-Host "    [OK] $text" -ForegroundColor Green }
function Warn($text) { Write-Host "    [!]  $text" -ForegroundColor Yellow }

function Find-Python {
    $probes = @(
        @('py', '-3.12'),
        @('py', '-3.11'),
        @('py', '-3.10'),
        @('py', '-3'),
        @('python')
    )
    foreach ($probe in $probes) {
        $exe = $probe[0]
        $pre = @($probe | Select-Object -Skip 1)
        if (-not (Get-Command $exe -ErrorAction SilentlyContinue)) { continue }
        & $exe @pre -c "import sys; sys.exit(0 if sys.version_info>=(3,10) else 1)" 2>&1 | Out-Null
        if ($LASTEXITCODE -ne 0) { continue }
        $path = (& $exe @pre -c "import sys; print(sys.executable)" 2>&1 | Select-Object -Last 1)
        if ($path -and (Test-Path -LiteralPath $path.ToString().Trim())) { return $path.ToString().Trim() }
    }
    return $null
}

function Test-PythonImports {
    param([string]$Code)
    & $venvPython -c $Code *> $null
    return ($LASTEXITCODE -eq 0)
}

Step 'Python 环境'
if (Test-Path -LiteralPath $venvPython) {
    $ver = (& $venvPython --version 2>&1) -replace 'Python\s*', ''
    Ok ".venv 已存在（Python $ver）"
} else {
    $sysPython = Find-Python
    if (-not $sysPython) {
        throw '没有找到可用的 Python（需要 3.10 及以上）。请先安装 https://www.python.org/downloads/ ，安装时勾选 Add Python to PATH，然后重新双击“启动.bat”。'
    }
    Ok "使用系统 Python：$sysPython"
    & $sysPython -m venv (Join-Path $root '.venv')
    if ($LASTEXITCODE -ne 0) { throw '创建 .venv 失败，请确认 Python 安装完整（含 venv 组件）。' }
    Ok '已创建 .venv'
}

Step '后端依赖'
$reqCore = Join-Path $backend 'requirements-core.txt'
$reqFull = Join-Path $backend 'requirements.txt'
$reqFile = if (Test-Path -LiteralPath $reqCore) { $reqCore } else { $reqFull }
$needInstall = $Force
if (-not $needInstall) {
    $needInstall = -not (Test-PythonImports -Code 'import fastapi, uvicorn, sqlalchemy, PIL, httpx, pandas, openpyxl, jieba, docx, pptx, reportlab, qrcode, multipart')
}
if ($needInstall) {
    & $venvPython -m pip install --upgrade pip --disable-pip-version-check --quiet
    Write-Host '    正在安装依赖，第一次可能要几分钟，请不要关闭窗口…'
    & $venvPython -m pip install -r $reqFile --disable-pip-version-check
    if ($LASTEXITCODE -ne 0) { throw "依赖安装失败，请检查网络后重试。也可以手动运行：`n  .venv\Scripts\python.exe -m pip install -r $reqFile" }
    Ok '依赖安装完成'
} else {
    Ok '依赖已就绪（加 -Force 可重装）'
}

Step '数据目录'
foreach ($d in @('data', 'data\uploads', 'data\exports')) {
    New-Item -ItemType Directory -Force -Path (Join-Path $backend $d) | Out-Null
}
New-Item -ItemType Directory -Force -Path (Join-Path $root 'deliverables') | Out-Null
Ok 'backend\data 就绪'

Step '配置文件'
$envFile = Join-Path $root '.env'
if (-not (Test-Path -LiteralPath $envFile)) {
    $sample = Join-Path $root '.env.example'
    if (Test-Path -LiteralPath $sample) {
        Copy-Item -LiteralPath $sample -Destination $envFile
        Ok '已由 .env.example 生成 .env（模型 Key 可留空，留空为基础分析模式）'
    }
} else {
    Ok '.env 已存在，保持不变'
}

Step '前端'
if (-not $SkipFrontend) {
    $distIndex = Join-Path $frontend 'dist\index.html'
    if (-not (Test-Path -LiteralPath $distIndex)) {
        throw '缺少已构建的 frontend/dist/index.html，请重新下载完整项目。'
    }
    Ok '使用仓库随附的前端构建'
}

if ($Shortcut) {
    $shortcutScript = Join-Path $PSScriptRoot 'shortcut.ps1'
    if (Test-Path -LiteralPath $shortcutScript) { & $shortcutScript }
}
exit 0
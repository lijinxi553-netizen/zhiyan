$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$client = Join-Path $root 'runtime\qq\QQ.exe'
Get-Process QQ -ErrorAction SilentlyContinue |
    Where-Object { $_.Path -eq $client } |
    Stop-Process -Force -ErrorAction SilentlyContinue

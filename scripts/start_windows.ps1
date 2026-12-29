param(
    [switch]$NoTunnel,
    [ValidateSet("cloudflared", "pinggy", "none")]
    [string]$Tunnel = "cloudflared"
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot

if (-not (Test-Path ".\.venv\Scripts\python.exe")) {
    throw ".venv가 없습니다. 먼저 .\scripts\setup_windows.ps1 를 실행해 주세요."
}

$Port = 8000
if (Test-Path ".env") {
    $line = Get-Content ".env" | Where-Object { $_ -match "^PORT=" } | Select-Object -First 1
    if ($line) {
        $parsed = $line.Split("=", 2)[1].Trim()
        if ($parsed -match "^\d+$") { $Port = [int]$parsed }
    }
}

if ($NoTunnel) {
    $Tunnel = "none"
}

if ($Tunnel -eq "cloudflared") {
    if (Get-Command cloudflared -ErrorAction SilentlyContinue) {
        Write-Host "Cloudflare Tunnel을 새 창에서 실행합니다 (https://*.trycloudflare.com 주소 확인)..." -ForegroundColor Cyan
        Start-Process powershell -ArgumentList "-NoExit", "-Command", "cloudflared tunnel --url http://127.0.0.1:$Port"
    } else {
        Write-Host "cloudflared가 없어 터널을 건너뜁니다. (대안: .\scripts\start_windows.ps1 -Tunnel pinggy)" -ForegroundColor Yellow
    }
} elseif ($Tunnel -eq "pinggy") {
    Write-Host "Pinggy SSH Tunnel을 새 창에서 실행합니다 (암호 프롬프트가 뜨면 Enter를 누르세요)..." -ForegroundColor Cyan
    Start-Process powershell -ArgumentList "-NoExit", "-Command", "ssh -o StrictHostKeyChecking=no -o PubkeyAuthentication=no -p 443 -R0:127.0.0.1:$Port free.pinggy.io"
}

Write-Host "음성 AI 대화 서버 시작: http://127.0.0.1:$Port" -ForegroundColor Green
& .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port $Port

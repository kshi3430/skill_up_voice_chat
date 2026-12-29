param(
    [switch]$NoTunnel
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

if (-not $NoTunnel) {
    if (Get-Command cloudflared -ErrorAction SilentlyContinue) {
        Write-Host "Cloudflare Tunnel을 새 창에서 실행합니다 (https://*.trycloudflare.com 주소 확인)..." -ForegroundColor Cyan
        Start-Process powershell -ArgumentList "-NoExit", "-Command", "cloudflared tunnel --url http://127.0.0.1:$Port"
    } else {
        Write-Host "cloudflared가 없어 터널을 건너뜁니다. 설치: winget install --id Cloudflare.cloudflared" -ForegroundColor Yellow
    }
}

Write-Host "음성 AI 대화 서버 시작: http://127.0.0.1:$Port" -ForegroundColor Green
& .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port $Port

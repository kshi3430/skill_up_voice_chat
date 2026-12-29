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

# 기존 구버전 서버 프로세스가 동일 포트를 점유 중이면 자동 종료해 최신 코드가 확실히 반영되도록 보장
try {
    $existingConns = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
    if ($existingConns) {
        $pids = $existingConns | Select-Object -ExpandProperty OwningProcess -Unique
        foreach ($procId in $pids) {
            if ($procId -and $procId -gt 4) {
                Write-Host "포트 $Port 점유 중인 이전 서버 프로세스(PID: $procId)를 종료합니다..." -ForegroundColor Yellow
                Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
            }
        }
        Start-Sleep -Milliseconds 600
    }
} catch {}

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

Write-Host "음성 AI 에이전트 서버 시작 (v0.4.0): http://127.0.0.1:$Port" -ForegroundColor Green
& .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port $Port

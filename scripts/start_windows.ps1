param(
    [switch]$NoTunnel,
    [ValidateSet("cloudflared", "pinggy", "none")]
    [string]$Tunnel = "none"
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot

if (-not (Test-Path ".\.venv\Scripts\python.exe")) {
    throw ".venv가 없습니다. 먼저 .\scripts\setup_windows.ps1 를 실행해 주세요."
}

$BindHost = "0.0.0.0"
$Port = 8000
$WhisperModel = "large-v3-turbo"
$OllamaModel = "gemma3:12b"
if (Test-Path ".env") {
    $hostLine = Get-Content ".env" | Where-Object { $_ -match "^HOST=" } | Select-Object -First 1
    if ($hostLine) {
        $parsedHost = $hostLine.Split("=", 2)[1].Trim()
        if ($parsedHost) { $BindHost = $parsedHost }
    }
    $portLine = Get-Content ".env" | Where-Object { $_ -match "^PORT=" } | Select-Object -First 1
    if ($portLine) {
        $parsedPort = $portLine.Split("=", 2)[1].Trim()
        if ($parsedPort -match "^\d+$") { $Port = [int]$parsedPort }
    }
    $whisperLine = Get-Content ".env" | Where-Object { $_ -match "^WHISPER_MODEL=" } | Select-Object -First 1
    if ($whisperLine) {
        $parsedWhisper = $whisperLine.Split("=", 2)[1].Trim()
        if ($parsedWhisper) { $WhisperModel = $parsedWhisper }
    }
    $ollamaLine = Get-Content ".env" | Where-Object { $_ -match "^OLLAMA_MODEL=" } | Select-Object -First 1
    if ($ollamaLine) {
        $parsedOllama = $ollamaLine.Split("=", 2)[1].Trim()
        if ($parsedOllama) { $OllamaModel = $parsedOllama }
    }
}

# 기존 구버전 서버 프로세스가 동일 포트를 점유 중이면 자동 종료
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

# 같은 네트워크의 팀원(프론트엔드)이 접속할 로컬 IP 표시
Write-Host "=== 팀원(프론트엔드) 연동용 로컬 IP 확인 ===" -ForegroundColor Cyan
try {
    $ips = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
        Where-Object { $_.IPAddress -notlike "127.*" -and $_.IPAddress -notlike "169.254.*" } |
        Select-Object -ExpandProperty IPAddress -Unique
    if ($ips) {
        foreach ($ip in $ips) {
            Write-Host "  -> http://${ip}:${Port}" -ForegroundColor Green
        }
    } else {
        Write-Host "  -> http://127.0.0.1:${Port}" -ForegroundColor Green
    }
} catch {
    Write-Host "  -> http://127.0.0.1:${Port}" -ForegroundColor Green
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

Write-Host "`n오늘밭 AI 서버 시작: http://${BindHost}:${Port}" -ForegroundColor Green
Write-Host "활성 모델: STT=$WhisperModel | LLM=$OllamaModel | TTS=edge-tts" -ForegroundColor Cyan
if ((Test-Path ".\frontend\dist\index.html") -or (Test-Path ".\static\frontend_dist\index.html")) {
    Write-Host "정식 현장 통역 웹 UI: http://127.0.0.1:${Port}/" -ForegroundColor Green
} else {
    Write-Host "백엔드 테스트 콘솔 (정식 웹 빌드 미포함 폴백): http://127.0.0.1:${Port}/" -ForegroundColor Yellow
}
Write-Host "백엔드 단독 디버그 콘솔: http://127.0.0.1:${Port}/console" -ForegroundColor Cyan
& .\.venv\Scripts\python.exe -m uvicorn app.main:app --host $BindHost --port $Port

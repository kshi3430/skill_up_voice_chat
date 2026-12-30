param(
    [switch]$ForceEnv
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot

function Resolve-SupportedPython {
    # faster-whisper / onnxruntime wheel이 안정적으로 지원되는 Python 3.12 -> 3.11 -> 3.10 -> 3.13 우선 탐색
    if (Get-Command py -ErrorAction SilentlyContinue) {
        foreach ($ver in @("3.12", "3.11", "3.10", "3.13")) {
            try {
                $null = & py "-$ver" -c "import sys; assert (3, 10) <= sys.version_info[:2] <= (3, 13)" 2>$null
                if ($LASTEXITCODE -eq 0) {
                    return @("py", "-$ver")
                }
            } catch {}
        }
    }

    if (Get-Command python -ErrorAction SilentlyContinue) {
        $verStr = & python -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')" 2>$null
        if ($verStr -in @("3.10", "3.11", "3.12", "3.13")) {
            return @("python")
        }
        throw "현재 기본 Python 버전($verStr)은 onnxruntime/faster-whisper가 지원하지 않습니다. 'winget install -e --id Python.Python.3.12' 설치 후 다시 실행해 주세요."
    }

    throw "Python이 설치되어 있지 않습니다. Python 3.11 또는 3.12를 설치해 주세요."
}

Write-Host "=== 1. Python 가상환경 확인 (3.10~3.13) ===" -ForegroundColor Cyan
$pyCmd = Resolve-SupportedPython

if (Test-Path ".\.venv\Scripts\python.exe") {
    $venvVer = & .\.venv\Scripts\python.exe -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')" 2>$null
    if ($venvVer -notin @("3.10", "3.11", "3.12", "3.13")) {
        Write-Host "기존 .venv 버전($venvVer)이 호환되지 않아 재생성합니다..." -ForegroundColor Yellow
        Remove-Item -Recurse -Force ".venv"
    }
}

if (-not (Test-Path ".\.venv\Scripts\python.exe")) {
    if ($pyCmd.Length -gt 1) {
        & $pyCmd[0] $pyCmd[1] -m venv .venv
    } else {
        & $pyCmd[0] -m venv .venv
    }
}

Write-Host "=== 2. 의존성 설치 ===" -ForegroundColor Cyan
& .\.venv\Scripts\python.exe -m pip install --upgrade pip
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt

Write-Host "=== 3. 환경 설정 파일(.env) 준비 및 레거시 자동 마이그레이션 ===" -ForegroundColor Cyan
if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    Write-Host ".env 파일을 새로 생성했습니다 (기본 모델: gemma3:12b)." -ForegroundColor Green
} elseif ($ForceEnv) {
    Copy-Item ".env" ".env.legacy.bak" -Force
    Copy-Item ".env.example" ".env" -Force
    Write-Host "기존 .env를 .env.legacy.bak으로 백업하고 .env.example로 갱신했습니다." -ForegroundColor Yellow
} else {
    $envText = Get-Content ".env" -Raw
    $isLegacy = ($envText -match "TTS_DEFAULT_VOICE=") -or ($envText -match "MAX_AGENT_STEPS=") -or ($envText -match "OLLAMA_MODEL=qwen2\.5:7b")
    $missingKeys = (-not ($envText -match "TTS_VOICE_VI=")) -or (-not ($envText -match "OLLAMA_KEEP_ALIVE="))
    if ($isLegacy -or $missingKeys) {
        Copy-Item ".env" ".env.legacy.bak" -Force
        Copy-Item ".env.example" ".env" -Force
        Write-Host "이전 버전(레거시/누락 키) .env가 감지되어 .env.legacy.bak으로 백업 후 오늘밭 AI 기본값(gemma3:12b)으로 갱신했습니다." -ForegroundColor Yellow
    } else {
        Write-Host "기존 .env가 최신 규격과 일치하므로 유지합니다. (강제 초기화: -ForceEnv)" -ForegroundColor Green
    }
}

$OllamaModel = "gemma3:12b"
if (Test-Path ".env") {
    $line = Get-Content ".env" | Where-Object { $_ -match "^OLLAMA_MODEL=" } | Select-Object -First 1
    if ($line) {
        $parsed = $line.Split("=", 2)[1].Trim()
        if ($parsed) { $OllamaModel = $parsed }
    }
}

Write-Host "=== 4. Ollama 확인 ===" -ForegroundColor Cyan
if (Get-Command ollama -ErrorAction SilentlyContinue) {
    Write-Host "Ollama 설치 확인됨. 모델($OllamaModel)을 다운로드/확인합니다..." -ForegroundColor Green
    ollama pull $OllamaModel
} else {
    Write-Host "Ollama가 설치되어 있지 않습니다." -ForegroundColor Yellow
    Write-Host "설치: winget install Ollama.Ollama  (또는 https://ollama.com/download)" -ForegroundColor Yellow
    Write-Host "설치 후 실행: ollama pull $OllamaModel" -ForegroundColor Yellow
}

Write-Host "=== 5. 터널 도구 확인 ===" -ForegroundColor Cyan
if (Get-Command cloudflared -ErrorAction SilentlyContinue) {
    Write-Host "cloudflared 설치 확인됨." -ForegroundColor Green
} else {
    Write-Host "cloudflared 미설치 (설치: winget install --id Cloudflare.cloudflared 또는 start_windows.ps1 -Tunnel pinggy 사용)" -ForegroundColor Yellow
}

Write-Host "=== 6. 프론트엔드(frontend/dist) 빌드 ===" -ForegroundColor Cyan
if ((Test-Path ".\frontend\package.json") -and (Get-Command npm -ErrorAction SilentlyContinue)) {
    Push-Location ".\frontend"
    try {
        npm ci --no-audit --no-fund
        # 단일 포트(FastAPI :8000) 동일 출처 상대 경로(./api) 연동을 위해 '.'로 빌드
        $prevApiBase = $env:VITE_API_BASE_URL
        $env:VITE_API_BASE_URL = "."
        npm run build
        $env:VITE_API_BASE_URL = $prevApiBase
        Write-Host "frontend/dist 빌드 완료 (http://127.0.0.1:8000/ 에서 정식 웹 UI 자동 서빙)." -ForegroundColor Green
    } catch {
        Write-Host "프론트엔드 빌드 중 오류 발생 (백엔드 단독 실행은 가능): $_" -ForegroundColor Yellow
    } finally {
        Pop-Location
    }
} elseif (Test-Path ".\frontend\package.json") {
    Write-Host "npm(Node.js)이 설치되어 있지 않아 frontend/dist 빌드를 건너뜁니다. (정식 웹 통합 시 Node.js 22+ 설치 후 재실행)" -ForegroundColor Yellow
}

Write-Host "`n설정 완료! 실행하려면: .\scripts\start_windows.ps1" -ForegroundColor Green

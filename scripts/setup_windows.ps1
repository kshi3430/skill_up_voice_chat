$ErrorActionPreference = "Stop"

Write-Host "=== 1. Python 가상환경 확인 ===" -ForegroundColor Cyan
if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    throw "Python이 설치되어 있지 않습니다. Python 3.10~3.12를 설치해 주세요."
}

if (-not (Test-Path ".venv")) {
    python -m venv .venv
}

Write-Host "=== 2. 의존성 설치 ===" -ForegroundColor Cyan
& .\.venv\Scripts\python.exe -m pip install --upgrade pip
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt

Write-Host "=== 3. 환경 설정 파일(.env) 준비 ===" -ForegroundColor Cyan
if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    Write-Host ".env 파일을 생성했습니다." -ForegroundColor Green
}

Write-Host "=== 4. Ollama 확인 ===" -ForegroundColor Cyan
if (Get-Command ollama -ErrorAction SilentlyContinue) {
    Write-Host "Ollama 설치 확인됨. 기본 대화 모델(qwen2.5:7b)을 확인합니다..." -ForegroundColor Green
    ollama pull qwen2.5:7b
} else {
    Write-Host "Ollama가 설치되어 있지 않습니다." -ForegroundColor Yellow
    Write-Host "설치: winget install Ollama.Ollama  (또는 https://ollama.com/download)" -ForegroundColor Yellow
    Write-Host "설치 후 실행: ollama pull qwen2.5:7b" -ForegroundColor Yellow
}

Write-Host "=== 5. cloudflared 확인 ===" -ForegroundColor Cyan
if (Get-Command cloudflared -ErrorAction SilentlyContinue) {
    Write-Host "cloudflared 설치 확인됨." -ForegroundColor Green
} else {
    Write-Host "cloudflared가 설치되어 있지 않습니다." -ForegroundColor Yellow
    Write-Host "설치: winget install --id Cloudflare.cloudflared" -ForegroundColor Yellow
}

Write-Host "`n설정 완료! 실행하려면: .\scripts\start_windows.ps1" -ForegroundColor Green

<#
.SYNOPSIS
    Launch ClaimAudit in 100% Local Private Mode using local Ollama (zero cloud APIs).
.EXAMPLE
    .\scripts\start-local-private.ps1
    .\scripts\start-local-private.ps1 -Model llama3.1:8b -Port 8000
#>
param(
    [string]$Model = "qwen2.5:7b",
    [int]$Port = 8000,
    [switch]$SkipPull
)

$ErrorActionPreference = "Stop"
$RepoRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
Set-Location $RepoRoot

Write-Host "==> ClaimAudit Local Private Mode (100% on-device via Ollama)" -ForegroundColor Green

$ollamaCmd = Get-Command ollama -ErrorAction SilentlyContinue
if (-not $ollamaCmd) {
    Write-Error "Ollama was not found in PATH. Install from https://ollama.com/download (or use docker-compose.offline.yml)."
}

# Check Ollama server is reachable on localhost
$ollamaOk = $false
try {
    $null = Invoke-WebRequest -UseBasicParsing "http://127.0.0.1:11434/api/tags" -TimeoutSec 3
    $ollamaOk = $true
} catch {
    Write-Host "Starting local Ollama daemon..." -ForegroundColor Yellow
    Start-Process -FilePath "ollama" -ArgumentList "serve" -WindowStyle Hidden
    Start-Sleep -Seconds 2
}

if (-not $SkipPull) {
    $tags = (Invoke-WebRequest -UseBasicParsing "http://127.0.0.1:11434/api/tags" -TimeoutSec 5).Content
    if ($tags -notmatch [regex]::Escape($Model)) {
        Write-Host "Pulling local model '$Model' (one-time download; offline afterward)..." -ForegroundColor Cyan
        & ollama pull $Model
    }
}

$py = if (Test-Path ".\.venv\Scripts\python.exe") { ".\.venv\Scripts\python.exe" } else { "python" }

$env:MOCK_LLM = "false"
$env:LLM_BASE_URL = "http://127.0.0.1:11434/v1"
$env:LLM_API_KEY = "ollama"
$env:LLM_MODEL = $Model
$env:LLM_FALLBACK_API_KEY = ""
$env:OFFLINE_PRIVACY_MODE = "true"
$env:DISABLE_URL_FETCH = "true"
$env:FEEDBACK_EMIT_STDOUT = "false"
$env:FEEDBACK_WEBHOOK_URL = ""
$env:DAILY_LIVE_LIMIT_PER_VISITOR = "0"
$env:DAILY_GLOBAL_LIVE_LIMIT = "0"
$env:MAX_FILE_MB = "50"
$env:MAX_PAGES = "50"
$env:MAX_CONCURRENT_VERIFICATIONS = "2"

Write-Host "Serving ClaimAudit locally at http://127.0.0.1:$Port (model: $Model, outbound URL fetch: DISABLED)" -ForegroundColor Green
& $py -m uvicorn backend.app.main:app --host 127.0.0.1 --port $Port

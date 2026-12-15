<#
.SYNOPSIS
    One-command launcher for Lita MVP development environment.
.DESCRIPTION
    Checks, reuses, or starts:
      1. Ollama daemon (127.0.0.1:11434) and checks for qwen3:8b
      2. FastAPI backend (127.0.0.1:8000) using .venv
      3. React Vite frontend (http://localhost:1420) using lita-ui
#>
[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"

$Root = $PSScriptRoot
if (-not $Root) {
    $Root = (Get-Location).Path
}

Write-Host "========================================" -ForegroundColor Cyan
Write-Host "  Lita MVP - One-Command Launcher       " -ForegroundColor Cyan
Write-Host "========================================" -ForegroundColor Cyan
Write-Host "Project root: $Root`n" -ForegroundColor DarkGray

# Helper: Test HTTP endpoint with bounded timeout
function Test-HttpEndpoint {
    param(
        [string]$Uri,
        [int]$TimeoutMs = 1500
    )
    try {
        $req = [System.Net.WebRequest]::Create($Uri)
        $req.Timeout = $TimeoutMs
        $resp = $req.GetResponse()
        $resp.Close()
        return $true
    } catch {
        return $false
    }
}

# ---------------------------------------------------------
# 1. Ollama Daemon Check / Startup
# ---------------------------------------------------------
Write-Host "[1/3] Checking Ollama service..." -ForegroundColor Yellow
$OllamaPort = 11434
$OllamaUrl = "http://127.0.0.1:$OllamaPort"
$OllamaReused = $false

if (Test-HttpEndpoint -Uri "$OllamaUrl/api/tags" -TimeoutMs 1500) {
    Write-Host "  -> Ollama is already running on port $OllamaPort (reused)." -ForegroundColor Green
    $OllamaReused = $true
} else {
    # Locate ollama executable
    $OllamaExe = (Get-Command ollama.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source)
    if (-not $OllamaExe -or -not (Test-Path $OllamaExe)) {
        $DefaultOllama = "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe"
        if (Test-Path $DefaultOllama) {
            $OllamaExe = $DefaultOllama
        }
    }

    if (-not $OllamaExe -or -not (Test-Path $OllamaExe)) {
        Write-Error "Ollama executable not found on PATH or at $env:LOCALAPPDATA\Programs\Ollama\ollama.exe. Please install Ollama or ensure it is in your PATH."
        return
    }

    Write-Host "  -> Starting Ollama serve in separate process ($OllamaExe)..." -ForegroundColor DarkGray
    Start-Process -FilePath "cmd.exe" -ArgumentList "/c `"$OllamaExe`" serve" -WindowStyle Minimized

    $Retries = 20
    $OllamaReady = $false
    for ($i = 1; $i -le $Retries; $i++) {
        Start-Sleep -Milliseconds 500
        if (Test-HttpEndpoint -Uri "$OllamaUrl/api/tags" -TimeoutMs 1000) {
            $OllamaReady = $true
            break
        }
    }

    if (-not $OllamaReady) {
        Write-Error "Ollama failed to respond at $OllamaUrl within 10 seconds."
        return
    }
    Write-Host "  -> Ollama started successfully on port $OllamaPort." -ForegroundColor Green
}

# Verify model availability
try {
    $req = [System.Net.WebRequest]::Create("$OllamaUrl/api/tags")
    $req.Timeout = 3000
    $resp = $req.GetResponse()
    $stream = $resp.GetResponseStream()
    $reader = New-Object System.IO.StreamReader($stream)
    $jsonText = $reader.ReadToEnd()
    $reader.Close()
    $resp.Close()

    $TagsData = $jsonText | ConvertFrom-Json
    $Models = @($TagsData.models | ForEach-Object { $_.name })
    if ($Models -notcontains "qwen3:8b" -and ($Models | Where-Object { $_ -like "qwen3:8b*" }).Count -eq 0) {
        Write-Warning "Model 'qwen3:8b' is not present in local Ollama repository."
        Write-Host "  Run this command to download it: ollama pull qwen3:8b`n" -ForegroundColor Yellow
    } else {
        Write-Host "  -> Verified model 'qwen3:8b' is present." -ForegroundColor Green
    }
} catch {
    Write-Warning "Could not verify Ollama models: $_"
}

# ---------------------------------------------------------
# 2. FastAPI Backend Check / Startup
# ---------------------------------------------------------
Write-Host "`n[2/3] Checking FastAPI Backend..." -ForegroundColor Yellow
$BackendPort = 8000
$BackendHealthUrl = "http://127.0.0.1:$BackendPort/health"
$BackendReused = $false

if (Test-HttpEndpoint -Uri $BackendHealthUrl -TimeoutMs 1500) {
    Write-Host "  -> Backend is already running on port $BackendPort (reused)." -ForegroundColor Green
    $BackendReused = $true
} else {
    $PythonExe = Join-Path $Root ".venv\Scripts\python.exe"
    if (-not (Test-Path $PythonExe)) {
        Write-Error "Virtual environment Python not found at: $PythonExe"
        return
    }

    Write-Host "  -> Starting FastAPI backend on port $BackendPort..." -ForegroundColor DarkGray
    $CmdArgs = "/c cd /d `"$Root`" && `"$PythonExe`" -m uvicorn server.app:app --host 127.0.0.1 --port $BackendPort"
    Start-Process -FilePath "cmd.exe" -ArgumentList $CmdArgs -WindowStyle Minimized

    $Retries = 20
    $BackendReady = $false
    for ($i = 1; $i -le $Retries; $i++) {
        Start-Sleep -Milliseconds 500
        if (Test-HttpEndpoint -Uri $BackendHealthUrl -TimeoutMs 1000) {
            $BackendReady = $true
            break
        }
    }

    if (-not $BackendReady) {
        Write-Error "Backend failed to respond at $BackendHealthUrl within 10 seconds."
        return
    }
    Write-Host "  -> Backend started successfully on port $BackendPort." -ForegroundColor Green
}

# ---------------------------------------------------------
# 3. React Frontend Check / Startup
# ---------------------------------------------------------
Write-Host "`n[3/3] Checking React Frontend (lita-ui)..." -ForegroundColor Yellow
$FrontendPort = 1420
$FrontendUrl = "http://localhost:$FrontendPort"
$FrontendReused = $false

if (Test-HttpEndpoint -Uri $FrontendUrl -TimeoutMs 1500) {
    Write-Host "  -> Frontend is already running on port $FrontendPort (reused)." -ForegroundColor Green
    $FrontendReused = $true
} else {
    $UiDir = Join-Path $Root "lita-ui"
    if (-not (Test-Path $UiDir)) {
        Write-Error "Frontend directory not found at: $UiDir"
        return
    }

    Write-Host "  -> Starting Vite dev server on port $FrontendPort..." -ForegroundColor DarkGray
    $CmdArgs = "/c cd /d `"$UiDir`" && npm.cmd run dev"
    Start-Process -FilePath "cmd.exe" -ArgumentList $CmdArgs -WindowStyle Minimized

    $Retries = 20
    $FrontendReady = $false
    for ($i = 1; $i -le $Retries; $i++) {
        Start-Sleep -Milliseconds 500
        if (Test-HttpEndpoint -Uri $FrontendUrl -TimeoutMs 1000) {
            $FrontendReady = $true
            break
        }
    }

    if (-not $FrontendReady) {
        Write-Error "Frontend failed to respond on $FrontendUrl within 10 seconds."
        return
    }
    Write-Host "  -> Frontend started successfully on port $FrontendPort." -ForegroundColor Green
}

# ---------------------------------------------------------
# Startup Summary
# ---------------------------------------------------------
Write-Host "`n========================================" -ForegroundColor Cyan
Write-Host "  Lita MVP Ready!                       " -ForegroundColor Cyan
Write-Host "========================================" -ForegroundColor Cyan
Write-Host "Ollama Service:   $OllamaUrl $(if ($OllamaReused) {'[reused]'} else {'[started]'})" -ForegroundColor Gray
Write-Host "Backend API:      http://127.0.0.1:$BackendPort $(if ($BackendReused) {'[reused]'} else {'[started]'})" -ForegroundColor Gray
Write-Host "Frontend UI:      $FrontendUrl $(if ($FrontendReused) {'[reused]'} else {'[started]'})`n" -ForegroundColor Gray
Write-Host "Open your browser to: $FrontendUrl" -ForegroundColor Green

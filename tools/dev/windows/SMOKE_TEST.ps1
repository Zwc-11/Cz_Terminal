$ErrorActionPreference = "Stop"

$root = (Resolve-Path "$PSScriptRoot\..\..\..").Path
$backendDir = Join-Path $root "backend\py"
$frontendDir = (Resolve-Path "$root\frontend").Path

$pythonPath = "python"

$sampleRoot = Join-Path $root "data\\sample"
$env:DATA_ROOT = $sampleRoot
& $pythonPath (Join-Path $root "tools\\dev\\generate_sample_data.py") --out $sampleRoot | Out-Null

function Wait-ForHttp {
  param (
    [string]$Url,
    [int]$Retries = 10
  )
  for ($i = 0; $i -lt $Retries; $i++) {
    try {
      $resp = Invoke-RestMethod -Uri $Url -TimeoutSec 10
      if ($null -ne $resp) {
        return $resp
      }
    } catch {
      Start-Sleep -Seconds 2
    }
  }
  throw "Endpoint not responding: $Url"
}

$backendPort = 8000
if (Get-NetTCPConnection -LocalPort $backendPort -State Listen -ErrorAction SilentlyContinue) {
  $backendPort = 8001
}

Write-Host "[smoke] Starting backend on port $backendPort..."
$backendArgs = "-m uvicorn bmxbt.api:app --host 127.0.0.1 --port $backendPort --app-dir $backendDir\src"
$backend = Start-Process -FilePath $pythonPath -ArgumentList $backendArgs -WorkingDirectory $backendDir -PassThru

Write-Host "[smoke] Starting frontend..."
$frontend = Start-Process -FilePath "npm.cmd" -ArgumentList "run dev -- --host 127.0.0.1 --port 5173" -WorkingDirectory $frontendDir -PassThru

try {
  $health = Wait-ForHttp -Url "http://127.0.0.1:$backendPort/health"
  $bars = Invoke-RestMethod -Uri "http://127.0.0.1:$backendPort/market/bars?symbol=BTCUSDT&tf=5m&start=2025-11-01&end=2025-11-02" -TimeoutSec 20
  if (-not $bars.data.bars -or $bars.data.bars.Count -lt 1) {
    throw "Backend bars check failed"
  }

  $front = Wait-ForHttp -Url "http://127.0.0.1:5173"

  Write-Host "[smoke] OK: backend + frontend responding"
} finally {
  if ($backend -and -not $backend.HasExited) {
    Stop-Process -Id $backend.Id -Force
  }
  if ($frontend -and -not $frontend.HasExited) {
    Stop-Process -Id $frontend.Id -Force
  }
}

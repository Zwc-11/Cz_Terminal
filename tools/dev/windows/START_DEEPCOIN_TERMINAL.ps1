param(
    [int]$BackendPort = 8000,
    [int]$FrontendPort = 5174,
    [switch]$KillStale
)

$ErrorActionPreference = "Stop"

function Resolve-ExistingPath {
    param([string[]]$Candidates)

    foreach ($candidate in $Candidates) {
        if ([string]::IsNullOrWhiteSpace($candidate)) {
            continue
        }
        if (Test-Path $candidate) {
            return (Resolve-Path $candidate).Path
        }
    }
    return $null
}

function Get-NpmCommand {
    $npmCommand = Get-Command npm.cmd -ErrorAction SilentlyContinue
    if ($npmCommand) {
        return $npmCommand.Source
    }

    $npmCommand = Get-Command npm -ErrorAction SilentlyContinue
    if ($npmCommand) {
        return $npmCommand.Source
    }

    return Resolve-ExistingPath @(
        "E:\Node\npm.cmd",
        "C:\Program Files\nodejs\npm.cmd"
    )
}

function Stop-ListeningProcess {
    param([int]$Port)

    $listeners = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
    foreach ($listener in $listeners) {
        try {
            Stop-Process -Id $listener.OwningProcess -Force -ErrorAction Stop
            Write-Host "Stopped stale listener on port $Port (PID $($listener.OwningProcess))."
        } catch {
            Write-Warning "Could not stop PID $($listener.OwningProcess) on port ${Port}: $($_.Exception.Message)"
        }
    }
}

$root = (Resolve-Path (Join-Path $PSScriptRoot "..\..\..")).Path
$python = Resolve-ExistingPath @(
    (Join-Path $root ".venv312\Scripts\python.exe"),
    (Join-Path $root ".venv\Scripts\python.exe")
)

if (-not $python) {
    throw "Could not find a repo Python environment at .venv312 or .venv."
}

$npm = Get-NpmCommand
if (-not $npm) {
    throw "Could not find npm.cmd. Install Node.js or update the script with your npm path."
}

if ($KillStale) {
    Stop-ListeningProcess -Port $BackendPort
    Stop-ListeningProcess -Port $FrontendPort
}

$dataRoot = Join-Path $root "data"
$backendAppDir = Join-Path $root "backend\py\src"
$frontendDir = Join-Path $root "frontend"

$backendCommand = @"
`$env:DATA_ROOT = '$dataRoot'
Set-Location '$root'
& '$python' -m bmxbt.cli trading-memory-init
& '$python' -m uvicorn bmxbt.api:app --host 127.0.0.1 --port $BackendPort --app-dir '$backendAppDir'
"@

$frontendCommand = @"
Set-Location '$frontendDir'
& '$npm' run dev -- --host 127.0.0.1 --port $FrontendPort
"@

Start-Process powershell.exe -ArgumentList @(
    "-NoExit",
    "-ExecutionPolicy", "Bypass",
    "-Command", $backendCommand
)

Start-Sleep -Seconds 2

Start-Process powershell.exe -ArgumentList @(
    "-NoExit",
    "-ExecutionPolicy", "Bypass",
    "-Command", $frontendCommand
)

Start-Sleep -Seconds 2

$frontendUrl = "http://127.0.0.1:$FrontendPort"
Start-Process $frontendUrl

Write-Host ""
Write-Host "Cz Terminal launch requested."
Write-Host "Backend expected at: http://127.0.0.1:$BackendPort"
Write-Host "Frontend expected at: $frontendUrl"
Write-Host ""
Write-Host "Tip: use -KillStale if an old process is still holding a port."

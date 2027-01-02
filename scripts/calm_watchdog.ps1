<#
.SYNOPSIS
    Bring the CALM stack back up after a reboot, and keep it up.

.DESCRIPTION
    Docker Desktop is a user-session application, not a Windows service. An
    unattended reboot -- a security update at 23:31, say -- leaves the engine
    down until somebody signs in. The containers' `restart: unless-stopped`
    policies are correct but powerless while the engine itself is stopped: that
    gap cost 7.9 hours on 2026-09-14 (boot 23:31, stack back at 07:02).

    This script closes it. Task Scheduler runs it at logon and every five
    minutes: it starts Docker Desktop if the process is gone, waits for the
    engine to answer, and runs `docker compose up -d` only when a service is
    actually missing. A healthy stack is never touched.

    Maintenance windows are respected. Create .calm-maintenance in the repo
    root and the watchdog stands down until the file is removed, so a
    deliberate `docker compose down` is never fought. That is the same
    hand-declared discipline utils/maintenance.py uses for scoring -- downtime
    is declared, never inferred.

.PARAMETER RepoRoot
    CALM checkout holding docker-compose.yml. Defaults to this script's parent.

.PARAMETER EngineTimeoutSeconds
    How long to wait for the Docker engine to answer before giving up.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\calm_watchdog.ps1
#>
[CmdletBinding()]
param(
    [string]$RepoRoot,
    [int]$EngineTimeoutSeconds = 300
)

# $PSScriptRoot is not populated while parameter defaults bind under Windows
# PowerShell 5.1, so the repo root is resolved here instead.
if (-not $RepoRoot) { $RepoRoot = Split-Path -Parent $PSScriptRoot }

# Native CLI calls are checked by $LASTEXITCODE, not by the error stream --
# docker writes ordinary progress and deprecation notices to stderr.
$ErrorActionPreference = 'Continue'

$DockerCli     = 'C:\Program Files\Docker\Docker\resources\bin\docker.exe'
$DockerDesktop = 'C:\Program Files\Docker\Docker\Docker Desktop.exe'
$Sentinel      = Join-Path $RepoRoot '.calm-maintenance'
$LogDir        = Join-Path $RepoRoot 'logs'
$LogFile       = Join-Path $LogDir 'watchdog.log'

if (-not (Test-Path $LogDir)) {
    New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
}

function Write-Log {
    param([string]$Message, [ValidateSet('INFO', 'WARN', 'ERROR')][string]$Level = 'INFO')
    $line = '{0} [{1}] {2}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Level, $Message
    try { Add-Content -Path $LogFile -Value $line -Encoding utf8 } catch { }
    Write-Host $line
}

# Keep the log from growing without bound; one generation back is plenty.
if ((Test-Path $LogFile) -and ((Get-Item $LogFile).Length -gt 5MB)) {
    Move-Item $LogFile "$LogFile.1" -Force -ErrorAction SilentlyContinue
}

# Run docker and hand back stdout cleanly. stderr goes to a file rather than
# through the pipeline: merging it with 2>&1 would wrap each line in an
# ErrorRecord and fold compose's "attribute `version` is obsolete" warning into
# the service list we are about to parse.
function Invoke-Docker {
    # Always called with an explicit array: passed as bare tokens, PowerShell
    # binds a switch-looking argument such as `-d` as a prefix of the parameter
    # name itself and the command never runs.
    param([Parameter(Mandatory = $true, Position = 0)][string[]]$DockerArgs)
    $errFile = [System.IO.Path]::GetTempFileName()
    try {
        $out = & $DockerCli @DockerArgs 2>$errFile
        return [pscustomobject]@{
            ExitCode = $LASTEXITCODE
            Lines    = @($out | Where-Object { $_ -and $_.ToString().Trim() })
            Stderr   = (Get-Content $errFile -Raw -ErrorAction SilentlyContinue)
        }
    } finally {
        Remove-Item $errFile -Force -ErrorAction SilentlyContinue
    }
}

if (-not (Test-Path (Join-Path $RepoRoot 'docker-compose.yml'))) {
    Write-Log "No docker-compose.yml under $RepoRoot -- wrong RepoRoot?" 'ERROR'
    exit 2
}

if (Test-Path $Sentinel) {
    Write-Log "Maintenance sentinel present ($Sentinel) -- standing down."
    exit 0
}

# Compose reads .env relative to the working directory, so run from the repo.
Push-Location $RepoRoot
try {
    # 1. The engine is a desktop app. If nobody launched it, launch it.
    $launchedNow = $false
    if (-not (Get-Process -Name 'Docker Desktop' -ErrorAction SilentlyContinue)) {
        if (-not (Test-Path $DockerDesktop)) {
            Write-Log "Docker Desktop not installed at $DockerDesktop" 'ERROR'
            exit 2
        }
        Write-Log 'Docker Desktop is not running -- starting it.' 'WARN'
        Start-Process -FilePath $DockerDesktop | Out-Null
        $launchedNow = $true
    }

    # 2. The process being up does not mean the engine answers yet; the Linux
    #    VM takes a minute or two from cold.
    $deadline = (Get-Date).AddSeconds($EngineTimeoutSeconds)
    $engineUp = $false
    while ((Get-Date) -lt $deadline) {
        if ((Invoke-Docker @('info', '--format', '{{.ServerVersion}}')).ExitCode -eq 0) {
            $engineUp = $true
            break
        }
        Start-Sleep -Seconds 10
    }

    if (-not $engineUp) {
        $why = if ($launchedNow) {
            "started it $EngineTimeoutSeconds s ago and it has not finished booting"
        } else {
            'it was already running, so the engine looks wedged -- restart Docker Desktop by hand'
        }
        Write-Log "Docker engine is not answering: $why." 'ERROR'
        exit 1
    }

    # 3. Compare what should be running against what is. Both lists come from
    #    compose itself, so renaming a service in docker-compose.yml needs no
    #    change here.
    $expected = Invoke-Docker @('compose', 'config', '--services')
    if ($expected.ExitCode -ne 0) {
        Write-Log "compose config failed: $($expected.Stderr)" 'ERROR'
        exit 1
    }
    $running = Invoke-Docker @('compose', 'ps', '--services', '--status=running')
    $missing = @($expected.Lines | Where-Object { $running.Lines -notcontains $_ })

    if ($missing.Count -eq 0) {
        Write-Log ('Stack healthy -- {0} running: {1}' -f $expected.Lines.Count, ($expected.Lines -join ', '))
        exit 0
    }

    # 4. Something is down. `up -d` starts what is stopped and creates what is
    #    missing; data lives in the calm_data volume and bind mounts, so a
    #    recreated container loses nothing.
    Write-Log ('Down: {0} -- running `docker compose up -d`.' -f ($missing -join ', ')) 'WARN'
    $up = Invoke-Docker @('compose', 'up', '-d')
    if ($null -eq $up -or $up.ExitCode -ne 0) {
        Write-Log "compose up failed (exit $($up.ExitCode)): $($up.Stderr)" 'ERROR'
        exit 1
    }

    $after = Invoke-Docker @('compose', 'ps', '--services', '--status=running')
    $still = @($expected.Lines | Where-Object { $after.Lines -notcontains $_ })
    if ($still.Count -eq 0) {
        Write-Log ('Recovered -- all {0} services running.' -f $expected.Lines.Count)
        exit 0
    }
    Write-Log ('Still down after `up -d`: {0}' -f ($still -join ', ')) 'ERROR'
    exit 1
} finally {
    Pop-Location
}

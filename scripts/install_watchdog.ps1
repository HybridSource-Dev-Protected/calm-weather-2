<#
.SYNOPSIS
    Register (or remove) the scheduled task that keeps the CALM stack up.

.DESCRIPTION
    Creates a task that runs scripts/calm_watchdog.ps1 at logon and every five
    minutes thereafter, so a reboot -- a security update, a power cut -- brings
    Docker Desktop and the four containers back without anyone at the keyboard.

    The task runs as you, with an interactive token, because Docker Desktop is
    a desktop application: a task running in session 0 can start the CLI but
    not the engine. It is launched through calm_watchdog.vbs so no console
    window appears on each run.

    One thing this script cannot do for you: Windows still has to reach a
    signed-in session before any of it runs. See the notes it prints at the end.

.PARAMETER Uninstall
    Remove the task instead of creating it.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\install_watchdog.ps1

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\install_watchdog.ps1 -Uninstall
#>
[CmdletBinding()]
param(
    [switch]$Uninstall
)

$ErrorActionPreference = 'Stop'

$TaskName = 'CALM Stack Watchdog'
$RepoRoot = Split-Path -Parent $PSScriptRoot
$Launcher = Join-Path $PSScriptRoot 'calm_watchdog.vbs'
$Watchdog = Join-Path $PSScriptRoot 'calm_watchdog.ps1'

if ($Uninstall) {
    if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-Host "Removed scheduled task '$TaskName'."
    } else {
        Write-Host "No scheduled task named '$TaskName' -- nothing to remove."
    }
    return
}

foreach ($required in @($Launcher, $Watchdog, (Join-Path $RepoRoot 'docker-compose.yml'))) {
    if (-not (Test-Path $required)) { throw "Missing $required" }
}

$user = "$env:USERDOMAIN\$env:USERNAME"
$start = '{0}T00:02:00' -f (Get-Date -Format 'yyyy-MM-dd')

# Registered from XML rather than New-ScheduledTaskTrigger: an indefinite
# repetition is expressed by omitting <Duration>, which the cmdlets in Windows
# PowerShell 5.1 will not produce.
$xml = @"
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Starts Docker Desktop and the CALM containers after a reboot, and re-checks every five minutes. Stands down while .calm-maintenance exists in the repo root.</Description>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <UserId>$user</UserId>
      <Delay>PT30S</Delay>
    </LogonTrigger>
    <TimeTrigger>
      <Enabled>true</Enabled>
      <StartBoundary>$start</StartBoundary>
      <Repetition>
        <Interval>PT5M</Interval>
        <StopAtDurationEnd>false</StopAtDurationEnd>
      </Repetition>
    </TimeTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>$user</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT1H</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>wscript.exe</Command>
      <Arguments>"$Launcher"</Arguments>
      <WorkingDirectory>$RepoRoot</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"@

Register-ScheduledTask -TaskName $TaskName -Xml $xml -Force | Out-Null
Write-Host "Registered '$TaskName' -- at logon (+30s) and every 5 minutes, as $user."

# Docker Desktop's own auto-start is belt to the watchdog's braces: it saves
# the first 30 seconds after sign-in. Report it rather than edit it, because
# Docker rewrites settings-store.json when it exits and would drop the change.
$store = Join-Path $env:APPDATA 'Docker\settings-store.json'
if (Test-Path $store) {
    $autoStart = (Get-Content $store -Raw | ConvertFrom-Json).AutoStart
    if ($autoStart -ne $true) {
        Write-Host ""
        Write-Host "Docker Desktop's own AutoStart is off. Turn it on in Docker Desktop:"
        Write-Host "  Settings > General > 'Start Docker Desktop when you sign in'"
    }
}

Write-Host ""
Write-Host "Still to do by hand -- Windows must reach a signed-in session before"
Write-Host "any of this runs, because Docker Desktop is not a Windows service:"
Write-Host "  Settings > Accounts > Sign-in options >"
Write-Host "    'Use my sign-in info to automatically finish setting up after an update'"
Write-Host "That covers update reboots, which is the case that cost 7.9 hours on 2026-09-14."
Write-Host "It does not cover power loss or a manual restart -- see docs/WATCHDOG.md."

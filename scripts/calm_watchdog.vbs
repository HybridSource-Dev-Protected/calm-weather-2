' Hidden launcher for calm_watchdog.ps1.
'
' The watchdog has to run in an interactive session: Docker Desktop is a
' desktop application and cannot be started from session 0. But an interactive
' scheduled task that calls powershell.exe directly flashes a console window on
' every run, and this one runs every five minutes. WScript.Shell.Run with a
' window style of 0 starts it genuinely hidden. That is the only reason this
' file exists.
Option Explicit

Dim shell, scriptDir, watchdog
Set shell = CreateObject("WScript.Shell")
scriptDir = Left(WScript.ScriptFullName, InStrRev(WScript.ScriptFullName, "\"))
watchdog = scriptDir & "calm_watchdog.ps1"

shell.Run "powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File """ & watchdog & """", 0, False

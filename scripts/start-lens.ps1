<#
.SYNOPSIS
  Starts the Second Brain Lens server (if it is not running) and opens it in the browser.

.PARAMETER NoBrowser
  Only start the server.

.PARAMETER Stop
  Stop the server.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\start-lens.ps1
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\start-lens.ps1 -Stop
#>
[CmdletBinding()]
param(
  [switch]$NoBrowser,
  [switch]$Stop
)

$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $PSScriptRoot
$Server = Join-Path $RepoRoot 'mod\server.py'
. (Join-Path $PSScriptRoot 'find-python.ps1')
$Python = Find-LensPython

if ($Stop) {
  & $Python $Server --stop
  exit $LASTEXITCODE
}

$answer = & $Python $Server --ensure --standalone | Select-Object -Last 1 | ConvertFrom-Json
if (-not $answer.ok) { throw $answer.error }
if ($answer.started) { Write-Host 'Server started.' } else { Write-Host 'Server was already running.' }
Write-Host "Second Brain Lens: $($answer.url)  (also http://127.0.0.1:$(([uri]$answer.url).Port))"
if (-not $NoBrowser) { Start-Process $answer.url }

<#
.SYNOPSIS
  Starts the Second Brain Lens server (if it is not running) and opens it in the browser.

.PARAMETER NoBrowser
  Only start the server.

.PARAMETER Stop
  Stop the server.

.PARAMETER Demo
  Use the sample notes in demo-vault on port 7433. Your own store and server are not touched.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\start-lens.ps1
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\start-lens.ps1 -Demo
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\start-lens.ps1 -Demo -Stop
#>
[CmdletBinding()]
param(
  [switch]$NoBrowser,
  [switch]$Stop,
  [switch]$Demo
)

$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $PSScriptRoot
$Server = Join-Path $RepoRoot 'mod\server.py'
. (Join-Path $PSScriptRoot 'find-python.ps1')
$Python = Find-LensPython

# Restored afterwards, so a demo run does not change this PowerShell window.
$oldStore = $env:AGENT_MEMORY_STORE
$oldPort = $env:LENS_PORT
try {
  if ($Demo) {
    $env:AGENT_MEMORY_STORE = Join-Path $RepoRoot 'demo-vault'
    $env:LENS_PORT = '7433'
  }

  if ($Stop) {
    & $Python $Server --stop
    exit $LASTEXITCODE
  }

  $answer = & $Python $Server --ensure | Select-Object -Last 1 | ConvertFrom-Json
  if (-not $answer.ok) { throw $answer.error }
  if ($answer.started) { Write-Host 'Server started.' } else { Write-Host 'Server was already running.' }
  Write-Host "Second Brain Lens: $($answer.url)  (also http://127.0.0.1:$(([uri]$answer.url).Port))"
  if (-not $NoBrowser) { Start-Process $answer.url }
} finally {
  $env:AGENT_MEMORY_STORE = $oldStore
  $env:LENS_PORT = $oldPort
}

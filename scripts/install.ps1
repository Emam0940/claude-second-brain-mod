<#
.SYNOPSIS
  Installs Second Brain Lens on Windows. A thin wrapper around scripts\setup.py.

.DESCRIPTION
  Sets up the memory engine, registers its hooks and MCP server, installs the
  second-brain-lens skill, copies missing starter notes, adds the memory rules to
  CLAUDE.md once, installs the Lens button and starts the server.

  Changed config files are backed up under <claude dir>\backups first. Nothing
  inside the Claude Desktop app is patched. Safe to run again.

.PARAMETER Scope
  user (default), project or local, as `claude plugin install --scope` takes it.

.PARAMETER NoLive
  Skip the engine's live reasoner check, which calls Claude and uses model tokens.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\install.ps1
#>
[CmdletBinding()]
param(
  [ValidateSet('user', 'project', 'local')]
  [string]$Scope = 'user',
  [switch]$NoLive,
  [switch]$Reinstall,
  [switch]$SkipLauncher,
  [switch]$NoStart
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'find-python.ps1')

$arguments = @((Join-Path $PSScriptRoot 'setup.py'), 'install', '--scope', $Scope)
if ($NoLive) { $arguments += '--no-live' }
if ($Reinstall) { $arguments += '--reinstall' }
if ($SkipLauncher) { $arguments += '--skip-launcher' }
if ($NoStart) { $arguments += '--no-start' }

$Python = Find-LensPython
& $Python @arguments
exit $LASTEXITCODE

<#
.SYNOPSIS
  Removes Second Brain Lens on Windows. A thin wrapper around scripts\setup.py.

.DESCRIPTION
  Stops the server and removes the Lens button and the second-brain-lens skill.
  Your memory store, book folders, knowledge-networks.json and backups are kept.

.PARAMETER All
  Also remove the memory hooks, the agent-memory MCP server and the CLAUDE.md rules.

.PARAMETER DeleteMemory
  Also delete the memory store, after you type DELETE. Implies -All.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\uninstall.ps1
#>
[CmdletBinding()]
param(
  [switch]$All,
  [switch]$DeleteMemory
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'find-python.ps1')

$arguments = @((Join-Path $PSScriptRoot 'setup.py'), 'uninstall')
if ($All) { $arguments += '--all' }
if ($DeleteMemory) { $arguments += '--delete-memory' }

$Python = Find-LensPython
& $Python @arguments
exit $LASTEXITCODE

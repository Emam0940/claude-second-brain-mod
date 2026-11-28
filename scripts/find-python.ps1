# Dot-sourced by the other scripts: picks the Python that runs the Lens.
function Find-LensPython {
  # System Python first, so the engine's venv is not held open by a running server.
  foreach ($name in 'python', 'py', 'python3') {
    $found = Get-Command $name -ErrorAction SilentlyContinue | Select-Object -First 1
    # The Microsoft Store alias is on PATH even when Python is not installed.
    if ($found -and $found.Source -notlike '*\WindowsApps\*') { return $found.Source }
  }
  $venv = Join-Path (Split-Path -Parent $PSScriptRoot) 'engine\.venv\Scripts\python.exe'
  if (Test-Path $venv) { return $venv }
  if (Get-Command uv -ErrorAction SilentlyContinue) {
    $managed = & uv python find 2>$null
    if ($LASTEXITCODE -eq 0 -and $managed) { return $managed }
  }
  throw 'Python 3.12+ was not found. Install it from https://www.python.org/downloads/'
}

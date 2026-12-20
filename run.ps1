$ErrorActionPreference = 'Stop'
$taskRoot = $PSScriptRoot
$taskPython = Join-Path $taskRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $taskPython)) {
    throw 'Create .venv and install requirements first; see README.md. The portable build needs no Python installation.'
}
Push-Location -LiteralPath $taskRoot
try {
    & $taskPython (Join-Path $taskRoot 'run_studio.py') @args
    exit $LASTEXITCODE
} finally {
    Pop-Location
}

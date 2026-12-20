param([switch]$SkipTests)
$ErrorActionPreference = 'Stop'
$taskPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $taskPython)) {
    throw 'Create .venv and install requirements-dev.txt first; see README.md.'
}
$taskArguments = @((Join-Path $PSScriptRoot 'tools\build.py'))
if ($SkipTests) { $taskArguments += '--skip-tests' }
& $taskPython @taskArguments
exit $LASTEXITCODE

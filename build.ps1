[CmdletBinding()]
param([string]$Python = $env:RALLYLENS_BUILD_PYTHON)
$ErrorActionPreference = 'Stop'
if (!$Python) {
    $Python = Join-Path $HOME '.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe'
}
if (!(Test-Path -LiteralPath $Python -PathType Leaf)) {
    throw 'Set RALLYLENS_BUILD_PYTHON to a stable Python 3.12.14 x64 python.exe.'
}
& $Python -I -B -X utf8 (Join-Path $PSScriptRoot 'build-support/assemble.py')
if ($LASTEXITCODE -ne 0) { throw 'RallyLens build failed. The previous bundle remains selected.' }

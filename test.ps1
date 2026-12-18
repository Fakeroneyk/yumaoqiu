[CmdletBinding()]
param(
    [switch]$Desktop,
    [switch]$Build,
    [string]$Python = $env:RALLYLENS_BUILD_PYTHON
)
$ErrorActionPreference = 'Stop'
if (!$Python) { $Python = Join-Path $HOME '.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe' }
$oldPath = $env:NODE_PATH
Push-Location -LiteralPath $PSScriptRoot
try {
    if ($Build) { & ./build.ps1 -Python $Python }
    $runtime = Join-Path $HOME '.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules'
    if (Test-Path -LiteralPath (Join-Path $runtime 'playwright')) {
        $env:NODE_PATH = (@($oldPath, $runtime) | Where-Object { $_ }) -join [IO.Path]::PathSeparator
    }
    $options = @('-B','-I','-X','utf8','tools/test_m0.py')
    if ($Desktop) { $options += '--desktop' }
    & $Python @options
    if ($LASTEXITCODE -ne 0) { throw 'RallyLens tests failed.' }
} finally {
    $env:NODE_PATH = $oldPath
    Pop-Location
}

[CmdletBinding()]
param([string]$Python = $env:RALLYLENS_BUILD_PYTHON)
$ErrorActionPreference = 'Stop'
# Explicit, optional online provisioning of public developer tools. Never called at runtime.
if (!$Python) { $Python = Join-Path $HOME '.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe' }
$root = Split-Path -Parent $PSScriptRoot
$cache = Join-Path $root '.local/deps'
$wheels = Join-Path $cache 'm0-wheels'
New-Item -ItemType Directory -Path $wheels -Force | Out-Null
$lock = Join-Path $PSScriptRoot 'requirements.lock'
& $Python -I -B -m pip --isolated --disable-pip-version-check download --no-deps --only-binary=:all: --require-hashes --index-url https://pypi.org/simple --timeout 60 -r $lock --dest $wheels
if ($LASTEXITCODE -ne 0) { throw 'Could not restore the pinned build wheels.' }
$analysis = Join-Path $cache 'analysis-wheels'
New-Item -ItemType Directory -Path $analysis -Force | Out-Null
$analysisLock = Join-Path $PSScriptRoot 'analysis.lock'
& $Python -I -B -m pip --isolated --disable-pip-version-check download --no-deps --only-binary=:all: --require-hashes --index-url https://pypi.org/simple --timeout 60 -r $analysisLock --dest $analysis
if ($LASTEXITCODE -ne 0) { throw 'Could not restore the pinned analysis wheel.' }
$name = 'microsoft.web.webview2.1.0.4402.50.nupkg'
$target = Join-Path $cache $name
$pin = 'CE932A5FC2E49A050839434EEC3D31F8FF0B7CB8E2FFCC79CB541B256F4B1F2B'
if (!(Test-Path -LiteralPath $target)) {
    $next = Join-Path $cache ([Guid]::NewGuid().ToString('N') + '.part')
    Invoke-WebRequest -Uri ('https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/1.0.4402.50/' + $name) -OutFile $next -TimeoutSec 90 -MaximumRedirection 0
    if ((Get-FileHash -LiteralPath $next).Hash -ne $pin) { throw 'SDK hash mismatch.' }
    [System.IO.File]::Move($next,$target)
}
if ((Get-FileHash -LiteralPath $target).Hash -ne $pin) { throw 'Unexpected SDK. Existing file not changed.' }
Write-Output 'Build dependencies restored.'

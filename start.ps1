[CmdletBinding()]
param([switch]$Diagnose)
$ErrorActionPreference = 'Stop'
$apps = Join-Path $PSScriptRoot 'out/app'
$key = (Get-Content -LiteralPath (Join-Path $apps 'current') -Raw).Trim()
if ($key -cnotmatch '^[a-f0-9]{12}$') { throw 'Invalid build marker.' }
$dir = Join-Path $apps $key
$exe = Join-Path $dir 'RallyLens.exe'
$manifest = Get-Content -LiteralPath (Join-Path $dir 'bundle.json') -Raw -Encoding utf8 | ConvertFrom-Json
if ($manifest.build -cne $key -or (Get-FileHash -LiteralPath $exe).Hash -ne $manifest.files.'RallyLens.exe') {
    throw 'Bundle integrity check failed.'
}
if ($Diagnose) {
    $app = Start-Process -FilePath $exe -WorkingDirectory $dir -WindowStyle Hidden -ArgumentList '--diagnose' -Wait -PassThru
    if ($app.ExitCode -ne 0) { throw 'Desktop diagnostics failed.' }
    Write-Output 'Local desktop startup passed.'
} else {
    # Explicit interactive launch by the user.
    Start-Process -FilePath $exe -WorkingDirectory $dir
}

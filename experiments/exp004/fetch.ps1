# Optional build-time download. Not used by the application or by probe.py.
$ErrorActionPreference = 'Stop'
$directory = Join-Path $PSScriptRoot '../../.local/deps'
New-Item -ItemType Directory -Force -Path $directory | Out-Null
$name = 'microsoft.web.webview2.1.0.4402.50.nupkg'
$destination = Join-Path $directory $name
$pin = 'CE932A5FC2E49A050839434EEC3D31F8FF0B7CB8E2FFCC79CB541B256F4B1F2B'
if (Test-Path -LiteralPath $destination) {
    if ((Get-FileHash -LiteralPath $destination).Hash -ne $pin) { throw 'Existing package differs. No files changed.' }
} else {
    $tmp = Join-Path $directory ([Guid]::NewGuid().ToString('N') + '.part')
    Invoke-WebRequest -Uri ('https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/1.0.4402.50/' + $name) -OutFile $tmp -TimeoutSec 90 -MaximumRedirection 0
    if ((Get-FileHash -LiteralPath $tmp).Hash -ne $pin) { throw 'Package SHA-256 mismatch, not enabled.' }
    Move-Item -LiteralPath $tmp -Destination $destination -ErrorAction Stop
}
Write-Output ('Verified ' + $name)

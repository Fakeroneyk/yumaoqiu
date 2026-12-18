[CmdletBinding()]
param([switch]$Publish)
$ErrorActionPreference = 'Stop'
$oldPath = $env:NODE_PATH
$oldPython = $env:PYTHONIOENCODING
Push-Location -LiteralPath $PSScriptRoot
try {
    $env:PYTHONIOENCODING = 'utf-8'
    $runtime = Join-Path $HOME '.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules'
    if (Test-Path -LiteralPath (Join-Path $runtime 'playwright')) {
        $env:NODE_PATH = (@($oldPath, $runtime) | Where-Object { $_ }) -join [IO.Path]::PathSeparator
    }
    $run = Join-Path '.local/freeze-runs' ([Guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $run -Force | Out-Null
    Write-Output "Evidence in $run"
    $checks = [Collections.Generic.List[object]]::new()
    function Invoke-BaselineCheck([string]$Name, [string]$Program, [string[]]$Options) {
        $log = Join-Path $run "$Name.log"
        & $Program @Options 2>&1 | Tee-Object -FilePath $log
        $code = $LASTEXITCODE
        $checks.Add([ordered]@{ test=$Name; exit=$code; sha256=(Get-FileHash -LiteralPath $log).Hash })
        ConvertTo-Json -Depth 4 -InputObject $checks | Set-Content -LiteralPath (Join-Path $run 'checks.json') -Encoding utf8
        if ($code -ne 0) { throw "Failed $Name" }
    }
    Invoke-BaselineCheck 'stage' 'python' @('-B','tools/freeze_design.py')
    Invoke-BaselineCheck 'diff' 'python' @('-B','tests/freeze.py')
    Invoke-BaselineCheck 'candidate' 'node' @('tests/freeze.cjs')
    $files = Get-ChildItem -LiteralPath 'out/freeze/v1.1' -Filter '*.html'
    if ($files.Count -ne 3) { throw 'Unexpected stage files' }
    $tech = @($files | Where-Object { $_.Name -like '*-技术设计.html' })
    $demo = @($files | Where-Object { $_.Name -like '*Demo.html' })
    if ($tech.Count -ne 1 -or $demo.Count -ne 1) { throw 'Invalid names' }
    Invoke-BaselineCheck 'layout' 'node' @('tests/technical_layout.cjs',$tech[0].FullName)
    Invoke-BaselineCheck 'ux' 'node' @('tests/ux_edges.cjs',$demo[0].FullName)
    if ($Publish) {
        Invoke-BaselineCheck 'publish' 'python' @('-B','tools/freeze_design.py','--publish')
        Invoke-BaselineCheck 'published' 'node' @('tests/freeze.cjs','--published')
    }
    Write-Output 'All design checks passed.'
} finally {
    $env:NODE_PATH = $oldPath
    $env:PYTHONIOENCODING = $oldPython
    Pop-Location
}

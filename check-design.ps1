[CmdletBinding()]
param(
    [switch]$BuildOnly,
    [switch]$ReplayLocalEvidence,
    [switch]$WithQA
)
$ErrorActionPreference = 'Stop'
$oldPath = $env:NODE_PATH
$oldPython = $env:PYTHONIOENCODING
Push-Location -LiteralPath $PSScriptRoot
try {
    $env:PYTHONIOENCODING = 'utf-8'
    python tools/build_design.py
    if ($LASTEXITCODE -ne 0) { throw 'Offline design build failed.' }
    if ($BuildOnly) { return }
    $runtime = Join-Path $HOME '.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules'
    if (Test-Path -LiteralPath (Join-Path $runtime 'playwright')) {
        $env:NODE_PATH = (@($oldPath, $runtime) | Where-Object { $_ }) -join [IO.Path]::PathSeparator
    }
    node -e "require.resolve('playwright')"
    if ($LASTEXITCODE -ne 0) { throw 'Playwright is required. See README.md.' }
    $pages = Get-ChildItem -LiteralPath 'out/v1.1' -Filter '*.html'
    $a = @($pages | Get-FileHash | ForEach-Object { $_.Hash })
    python tools/build_design.py
    if ($LASTEXITCODE -ne 0) { throw 'Rebuild failed.' }
    $b = @($pages | Get-FileHash | ForEach-Object { $_.Hash })
    if ($a.Count -ne 3 -or (Compare-Object $a $b)) { throw 'Non-reproducible output.' }
    python -B tests/technical.py
    if ($LASTEXITCODE -ne 0) { throw 'Technical cross-check failed.' }
    $suite = @('design','evidence','growth_design','hub_design','review_flow','ranking','vision_edges','ux_edges','technical_layout')
    if ($ReplayLocalEvidence) { $suite += 'scene_replay' }
    if ($WithQA) { $suite += 'qa_draft' }
    $dir = Join-Path '.local/design-runs' ([Guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $dir -Force | Out-Null
    Write-Output "Evidence in $dir"
    $results = @()
    $failed = @()
    foreach ($name in $suite) {
        $test = Join-Path 'tests' ($name + '.cjs')
        node --check $test
        if ($LASTEXITCODE -eq 0) {
            node $test | Tee-Object -FilePath (Join-Path $dir ($name + '.log'))
        }
        $code = $LASTEXITCODE
        $results += [ordered]@{ suite=$name; sha256=(Get-FileHash -LiteralPath $test).Hash; exit=$code }
        if ($code -ne 0) { $failed += $name }
    }
    $after = @($pages | Get-FileHash | ForEach-Object { $_.Hash })
    if (Compare-Object $a $after) { $failed += 'input-changed' }
    [ordered]@{ hashes=$after; suites=$results; failed=$failed } | ConvertTo-Json -Depth 5 |
        Set-Content -Encoding utf8 -LiteralPath (Join-Path $dir 'result.json')
    if ($failed.Count) { throw ("Failed: " + ($failed -join ', ')) }
    Write-Output 'PASS - offline prototype development checks only.'
} finally {
    $env:NODE_PATH = $oldPath
    $env:PYTHONIOENCODING = $oldPython
    Pop-Location
}

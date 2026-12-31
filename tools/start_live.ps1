#requires -Version 5.1
[CmdletBinding()]
param([switch]$BuildOnly)

$ErrorActionPreference = 'Stop'
$root = [IO.Path]::GetDirectoryName($PSScriptRoot)

# Keep the launcher ASCII for Windows PowerShell 5.1. Decode only literal messages.
$errorText = [regex]::Unescape('\u65e0\u6cd5\u751f\u6210\u7fbd\u8ff9\u9875\u9762\u3002\u8bf7\u68c0\u67e5 Python\u3001\u79bb\u7ebf\u6a21\u578b\u548c\u9879\u76ee\u6587\u4ef6\u3002')
$fallback = [regex]::Unescape('\u82e5\u5df2\u6709\u751f\u6210\u7684\u9875\u9762\uff0c\u8bf7\u5728 Edge \u4e2d\u76f4\u63a5\u6253\u5f00 ') + 'out\live\<version>\RallyLens.html'
try {
    if ($root -notmatch '^[A-Za-z]:\\' -or [IO.DriveInfo]::new($root.Substring(0,3)).DriveType -eq 'Network') {
        throw 'local drive required'
    }
    $python = (Get-Command -Name python.exe -CommandType Application | Select-Object -First 1).Source
    Push-Location -LiteralPath $root
    try {
        $lines = @(& $python -I -B -X utf8 tools/build_live.py 2>$null)
        if ($LASTEXITCODE -ne 0 -or $lines.Count -ne 1 -or
            $lines[0] -cnotmatch '^out/live/[0-9a-f]{12}/RallyLens\.html$') {
            throw 'unexpected build result'
        }
    } finally {
        Pop-Location
    }
    $relative = $lines[0]
    $page = [IO.Path]::Combine($root,$relative.Replace('/','\'))
    if (-not [IO.File]::Exists($page)) { throw 'missing page' }
    if ($BuildOnly) {
        Write-Output $relative
        return
    }

    $errorText = [regex]::Unescape('\u65e0\u6cd5\u542f\u52a8\u672c\u673a Edge \u7a97\u53e3\u3002')
    $fallback = [regex]::Unescape('\u8bf7\u5728 Edge \u4e2d\u76f4\u63a5\u6253\u5f00 ') + $relative
    $edge = $null
    foreach ($base in 'ProgramFilesX86','ProgramFiles','LocalApplicationData') {
        $folder = [Environment]::GetFolderPath($base)
        if (-not $folder) { continue }
        $path = [IO.Path]::Combine($folder,'Microsoft\Edge\Application\msedge.exe')
        if ([IO.File]::Exists($path)) { $edge = $path; break }
    }
    if (-not $edge) { throw 'Edge not found' }

    $profile = $root
    foreach ($part in '.local','live-browser') {
        $profile = [IO.Path]::Combine($profile,$part)
        [void][IO.Directory]::CreateDirectory($profile)
        if ([IO.File]::GetAttributes($profile) -band [IO.FileAttributes]::ReparsePoint) {
            throw 'linked profile'
        }
    }
    $uri = [Uri]::new($page)
    if (-not $uri.IsFile -or $uri.IsUnc -or $uri.LocalPath -cne $page) { throw 'unexpected URI' }
    # No shell expansion. Preserve Unicode and spaces in the dedicated profile.
    $launch = [Diagnostics.ProcessStartInfo]::new($edge)
    $launch.UseShellExecute = $false
    $launch.WorkingDirectory = $root
    $launch.WindowStyle = [Diagnostics.ProcessWindowStyle]::Maximized
    $launch.Arguments = '--app="' + $uri.AbsoluteUri + '" --user-data-dir="' + $profile + '"' +
        ' --start-maximized --new-window --no-first-run --no-default-browser-check' +
        ' --disable-extensions --disable-sync --disable-background-networking' +
        ' --host-resolver-rules="MAP * ~NOTFOUND"'
    [Diagnostics.Process]::Start($launch).Dispose()
} catch {
    [Console]::Error.WriteLine($errorText)
    [Console]::Error.WriteLine($fallback)
    exit 1
}

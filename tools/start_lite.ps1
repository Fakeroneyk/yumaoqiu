#requires -Version 5.1
param([switch]$BuildOnly)

$ErrorActionPreference = 'Stop'
$root = [IO.Path]::GetDirectoryName($PSScriptRoot)
$fx = [IO.Path]::Combine([Environment]::GetFolderPath('Windows'), 'Microsoft.NET\Framework64\v4.0.30319')
$csc = [IO.Path]::Combine($fx, 'csc.exe')
$sdk = [IO.Path]::Combine($root, 'out\app\ddadca0cf491')
$dlls = [ordered]@{
    'Microsoft.Web.WebView2.Core.dll' = 'E0D7CE1A7CD11F5BA3CA15986EEF8FEE405B40B72AA69D0FA98030BAA910B9E7'
    'Microsoft.Web.WebView2.WinForms.dll' = '8427511721A4CB7ADA8D0E4466A46EF34106A20F9DFDF51F3FF0B12D969EC494'
    'WebView2Loader.dll' = 'AAB9CEDC175F7C4173A864E4D8B5708CCDE7A2BD5FD07EA7365E85944E6AAFF3'
}
$resources = [ordered]@{
    '羽迹简版.html' = 'index.html'
    'components\rl_lite\lite.css' = 'lite.css'
    'components\rl_lite\ledger.js' = 'ledger.js'
    'components\rl_lite\motion.js' = 'motion.js'
    'components\rl_lite\digits.js' = 'digits.js'
    'components\rl_lite\score.js' = 'score.js'
    'components\rl_lite\lite.js' = 'lite.js'
}
$sources = @('components\rl_lite\Window.cs','components\rl_lite\Preview.cs')
$manifest = 'src\launcher\app.manifest'
$locks = [Collections.Generic.List[IO.FileStream]]::new()

function Assert-LitePath([string]$Path) {
    for ($part = $Path; $part; $part = [IO.Path]::GetDirectoryName($part)) {
        if ([IO.File]::GetAttributes($part) -band 0x441400) { throw 'link' }
    }
}

function Read-LiteHash([string]$Path) {
    Assert-LitePath $Path
    $file = [IO.File]::OpenRead($Path)
    $locks.Add($file)
    return [BitConverter]::ToString($sha.ComputeHash($file)).Replace('-','')
}

$message = '请确认项目在本机磁盘，Windows 已启用 .NET Framework 4.8。'
try {
    if ($root -notmatch '^[A-Za-z]:\\' -or [IO.DriveInfo]::new($root.Substring(0,3)).DriveType -ne 'Fixed') { throw 'drive' }
    Add-Type -AssemblyName System.Security
    $sha = [Security.Cryptography.SHA256]::Create()
    $id = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value + (Read-LiteHash $csc)
    $message = '请确认项目源码、简版页面和第 37 版的 WebView2 组件完整。'
    foreach ($path in @($PSCommandPath) + $sources + @($manifest) + @($resources.Keys)) {
        $id += Read-LiteHash ([IO.Path]::Combine($root, $path))
    }
    foreach ($name in $dlls.Keys) {
        if ((Read-LiteHash ([IO.Path]::Combine($sdk, $name))) -cne $dlls[$name]) { throw 'sdk' }
    }
    $digest = $sha.ComputeHash([Text.Encoding]::ASCII.GetBytes($id))
    $version = [BitConverter]::ToString($digest).Replace('-','').Substring(0,16).ToLowerInvariant()
    $parent = [IO.Path]::Combine($root,'out\lite-win')
    $folder = [IO.Path]::Combine($parent,$version)
    $exe = [IO.Path]::Combine($folder,'羽迹.exe')
    $receipt = [IO.Path]::Combine($folder,'build.bin')
    $message = '无法生成羽迹简版。请检查项目目录的写入权限、可用空间和 Windows 组件。'
    [void][IO.Directory]::CreateDirectory($parent)
    Assert-LitePath $parent
    if (-not [IO.Directory]::Exists($folder)) {
        [void](New-Item -Path $folder -ItemType Directory)
        Assert-LitePath $folder
        $argsList = @('/nologo','/noconfig','/nostdlib+','/target:winexe','/platform:x64','/codepage:65001',
            '/main:LiteWindow',"/win32manifest:$manifest","/out:$exe")
        foreach ($ref in 'mscorlib','System','System.Core','System.Web.Extensions','System.Drawing','System.Windows.Forms') {
            $argsList += "/r:$fx\$ref.dll"
        }
        foreach ($name in $dlls.Keys) {
            $dest = [IO.Path]::Combine($folder, $name)
            [IO.File]::Copy([IO.Path]::Combine($sdk,$name), $dest, $false)
            # Framework csc treats commas in absolute /r paths as separators.
            if ($name.StartsWith('Microsoft.')) { $argsList += "/r:out\lite-win\$version\$name" }
        }
        foreach ($name in $resources.Keys) { $argsList += "/resource:$name,$($resources[$name])" }
        Push-Location -LiteralPath $root
        try {
            $messages = & $csc @argsList @sources 2>&1
            if ($LASTEXITCODE -ne 0) {
                if ($BuildOnly) { $messages | ForEach-Object { [Console]::Error.WriteLine($_) } }
                throw 'compile'
            }
        } finally { Pop-Location }
        # Bind the exact executable to these inputs and this Windows user.
        $bytes = [Text.Encoding]::ASCII.GetBytes((Read-LiteHash $exe))
        $sealed = [Security.Cryptography.ProtectedData]::Protect($bytes,$digest,'CurrentUser')
        $stream = [IO.File]::Open($receipt,'CreateNew','Write','None')
        try { $stream.Write($sealed,0,$sealed.Length) } finally { $stream.Dispose() }
    }
    $message = '简版程序的本机校验未通过。请核对 out\lite-win 下对应版本的文件。'
    Assert-LitePath $folder
    if ([IO.Directory]::GetFileSystemEntries($folder).Length -ne 5) { throw 'unexpected files' }
    foreach ($name in $dlls.Keys) {
        if ((Read-LiteHash ([IO.Path]::Combine($folder,$name))) -cne $dlls[$name]) { throw 'dependency' }
    }
    Assert-LitePath $receipt
    if ([IO.FileInfo]::new($receipt).Length -gt 4096) { throw 'receipt' }
    $saved = [Security.Cryptography.ProtectedData]::Unprotect([IO.File]::ReadAllBytes($receipt),$digest,'CurrentUser')
    if ((Read-LiteHash $exe) -cne [Text.Encoding]::ASCII.GetString($saved)) { throw 'program' }
    if ($BuildOnly) { Write-Output "out\lite-win\$version\羽迹.exe" }
    else {
        $message = '无法启动羽迹，请检查本机运行权限。'
        # Start-Process interprets square brackets in a working directory as wildcards.
        $launch = [Diagnostics.ProcessStartInfo]::new($exe)
        $launch.WorkingDirectory = $folder
        $launch.UseShellExecute = $false
        [Diagnostics.Process]::Start($launch).Dispose()
    }
} catch {
    [Console]::Error.WriteLine($message)
    exit 1
} finally {
    foreach ($file in $locks) { $file.Dispose() }
    if ($sha) { $sha.Dispose() }
}

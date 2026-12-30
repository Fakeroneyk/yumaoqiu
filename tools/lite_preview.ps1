#requires -Version 5.1
param([string]$InputFile, [switch]$NoReveal)

$ErrorActionPreference = 'Stop'
$root = [IO.Path]::GetDirectoryName($PSScriptRoot)

function Assert-LocalPreviewPath([string]$Path) {
    # Reject remote paths before asking the filesystem about the selected file.
    if ($Path -notmatch '^[A-Za-z]:\\' -or $Path.Substring(2) -match '[:/"<>|?*\x00-\x1f]' -or
        [IO.Path]::GetFullPath($Path) -cne $Path -or
        [IO.DriveInfo]::new($Path.Substring(0,3)).DriveType -ne [IO.DriveType]::Fixed) {
        throw 'path'
    }
    $part = $Path.Substring(0,3)
    foreach ($item in $Path.Substring(3).Split('\')) {
        $part = [IO.Path]::Combine($part, $item)
        # Reject junctions, symlinks, offline files and placeholders.
        if ([IO.File]::GetAttributes($part) -band 0x441400) { throw 'link' }
    }
}

$video = $tool = $null
$failure = '请在原项目目录中运行，并确认本机的第 37 版转换工具完整。'
try {
    $exe = [IO.Path]::Combine($root, 'out\app\ddadca0cf491\core\media\ffmpeg.exe')
    Assert-LocalPreviewPath $exe
    $tool = [IO.File]::OpenRead($exe)
    $sha = [Security.Cryptography.SHA256]::Create()
    try { $hash = [BitConverter]::ToString($sha.ComputeHash($tool)).Replace('-','') }
    finally { $sha.Dispose() }
    if ($hash -ne '0458A1C186B23BA7ADC9BCFCA30D9E681F1EA6D81BD9F7EA957DD7BC9B0E3A0C') { throw 'tool' }

    $failure = '请选择本机固定磁盘上已下载的 MP4、MOV、M4V、MKV 或 WebM 录像。'
    if (-not $PSBoundParameters.ContainsKey('InputFile')) {
        Add-Type -AssemblyName System.Windows.Forms
        $picker = [Windows.Forms.OpenFileDialog]::new()
        try {
            $picker.Title = '羽迹 · 选择一份本机录像'
            $picker.Filter = '录像|*.mp4;*.mov;*.m4v;*.mkv;*.webm'
            $picker.DereferenceLinks = $false
            $picker.InitialDirectory = $root
            if ($picker.ShowDialog() -ne [Windows.Forms.DialogResult]::OK) { exit 2 }
            $InputFile = $picker.FileName
        } finally { $picker.Dispose() }
    }
    Assert-LocalPreviewPath $InputFile
    $format = switch ([IO.Path]::GetExtension($InputFile)) {
        { $_ -in '.mp4','.mov','.m4v' } { 'mov' }
        { $_ -in '.mkv','.webm' } { 'matroska' }
        default { throw 'format' }
    }
    $video = [IO.File]::OpenRead($InputFile)
    if ($video.Length -eq 0) { throw 'empty' }

    $failure = '请确认项目的 .local 目录位于可写的本机磁盘，并检查剩余空间。'
    $dir = $root
    foreach ($name in '.local','lite-preview') {
        $dir = [IO.Path]::Combine($dir,$name)
        if (-not [IO.Directory]::Exists($dir)) { [void][IO.Directory]::CreateDirectory($dir) }
        Assert-LocalPreviewPath $dir
    }
    $stem = 'RL-' + [DateTime]::Now.ToString('yyyyMMdd-HHmmss') + '-' + [guid]::NewGuid().ToString('N')
    $temp = [IO.Path]::Combine($dir,$stem + '.partial')
    $final = [IO.Path]::Combine($dir,$stem + '.mp4')

    Write-Host '正在制作兼容副本，长录像需要一些时间。原片保持不变。按 Ctrl+C 可停止。'
    $failure = '转换未完成。请检查录像、编码和剩余空间。未完成的 .partial 文件不能用于复盘。'
    $scale = 'scale=min(1280\,iw):min(720\,ih):force_original_aspect_ratio=decrease:force_divisible_by=2'
    $flags = @(
        '-nostdin','-n','-loglevel','quiet','-xerror','-nostats','-progress','pipe:1',
        '-protocol_whitelist','file','-f',$format,'-i',$InputFile,
        '-map','0:V:0','-map','0:a:0?','-map_metadata','-1','-map_chapters','-1',
        '-vf',$scale,'-fps_mode','vfr','-c:v','libx264','-pix_fmt','yuv420p',
        '-threads','4','-preset','veryfast','-crf','23',
        '-c:a','aac','-ac','2','-b:a','128k','-abort_on','empty_output_stream','-f','mp4',$temp
    )
    & $exe @flags | ForEach-Object {
        if ($_ -match '^out_time=(\d+:\d\d:\d\d)') {
            Write-Progress -Activity '羽迹 · 转换录像' -Status ('已处理至 ' + $Matches[1])
        }
    }
    Write-Progress -Activity '羽迹 · 转换录像' -Completed
    if ($LASTEXITCODE -ne 0 -or [IO.FileInfo]::new($temp).Length -eq 0) { throw 'conversion' }
    [IO.File]::Move($temp, $final)
} catch {
    Write-Host $failure
    exit 1
} finally {
    if ($video) { $video.Dispose() }
    if ($tool) { $tool.Dispose() }
}

Write-Host '转换完成。请把以下副本拖入“羽迹简版.html”。'
Write-Host ('.local\lite-preview\' + [IO.Path]::GetFileName($final))
if (-not $NoReveal) {
    try {
        Start-Process -FilePath "$env:WINDIR\explorer.exe" -ArgumentList ('/select,"' + $final + '"') -WindowStyle Normal
    } catch {
        Write-Host '请在项目的 .local\lite-preview 目录中找到上述文件。'
    }
}
exit 0

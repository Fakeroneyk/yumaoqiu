// TEST-263. Synthetic, silent H.264 input. The player gets no expected result.
'use strict'
const {execFileSync} = require('node:child_process')
const fs = require('node:fs')
const path = require('node:path')
const ffmpeg = path.resolve(__dirname, '../../out/app/ddadca0cf491/core/media/ffmpeg.exe')

// Render the five 160 x 64 tiles once per test process, entirely in memory.
let strip
function scoreboard() {
  if (strip) return strip
  const draw = `
    $ErrorActionPreference = 'Stop'
    Add-Type -AssemblyName System.Drawing
    $bitmap = [Drawing.Bitmap]::new(160, 320)
    $g = [Drawing.Graphics]::FromImage($bitmap)
    $font = [Drawing.Font]::new('Segoe UI', 36, [Drawing.FontStyle]::Bold, [Drawing.GraphicsUnit]::Pixel)
    if ($font.Name -ne 'Segoe UI') { throw 'Segoe UI not available' }
    $format = [Drawing.StringFormat]::new()
    $format.Alignment = $format.LineAlignment = [Drawing.StringAlignment]::Center
    $g.TextRenderingHint = [Drawing.Text.TextRenderingHint]::AntiAliasGridFit
    $g.Clear([Drawing.Color]::Black)
    $y = 0
    foreach ($label in '0 : 0','1 : 0','1 : 1','2 : 0') {
      $g.DrawString($label, $font, [Drawing.Brushes]::White, [Drawing.RectangleF]::new(0,$y,160,64), $format)
      $y += 64
    }
    $data = [IO.MemoryStream]::new()
    $bitmap.Save($data, [Drawing.Imaging.ImageFormat]::Png)
    [Console]::Write([Convert]::ToBase64String($data.ToArray()))
  `
  const ps = path.join(process.env.SystemRoot, 'System32/WindowsPowerShell/v1.0/powershell.exe')
  strip = Buffer.from(execFileSync(ps, ['-NoProfile','-NonInteractive','-Command',draw],
    {windowsHide:true, timeout:15000, encoding:'ascii'}), 'base64')
  return strip
}

module.exports = function makeScore(dir, kind) {
  // Zero-based frame numbers at 24 fps. Scoring changes at 3.5 and 8.5 s.
  const tiles = {
    game: 'gte(n,84)+gte(n,204)', jump: '3*gte(n,84)', blank: '4',
    flash: 'between(n,84,101)', cut: 'gte(n,84)+gte(n,204)'
  }
  if (!Object.hasOwn(tiles, kind)) throw new Error('Unknown score fixture')
  const cut = kind === 'cut'
    ? ",drawbox=c=0xc9a376:t=fill:enable='gte(n,84)',drawgrid=w=40:h=80:t=9:c=0x50354f:enable='gte(n,84)'"
    : ''
  const graph = [
    `[0:v]loop=loop=-1:size=1:start=0,setpts=N/(24*TB),crop=160:64:0:'64*(${tiles[kind]})'[score]`,
    'color=c=0x142d39:s=640x360:r=24:d=12,drawgrid=w=128:h=60:t=2:c=0x406864' + cut + '[field]',
    'color=c=0xd9ef9b:s=32x32:r=24:d=12[marker]',
    "[field][marker]overlay=x='304+260*sin(2*t)':y='200+80*cos(3*t)'[moving]",
    '[moving][score]overlay=32:24:shortest=1'
  ].join(';')
  const input = scoreboard()
  const folder = path.resolve(dir)
  fs.mkdirSync(folder, {recursive:true})
  const file = path.join(fs.mkdtempSync(path.join(folder,'score-')), 'fixture.mp4')
  execFileSync(ffmpeg, ['-hide_banner','-v','error','-nostdin','-n',
    '-f','image2pipe','-framerate','24','-c:v','png','-i','pipe:0',
    '-filter_complex',graph,'-frames:v','288','-an','-c:v','libx264','-preset','ultrafast',
    '-crf','14','-pix_fmt','yuv420p','-movflags','+faststart',file],
  {input,windowsHide:true,timeout:30000})
  return file
}

// TEST-267. Synthetic 620 s clips with a scan boundary at 600 s.
'use strict'
const path = require('node:path')
const {execFileSync} = require('node:child_process')
const ffmpeg = path.resolve(__dirname, '../../out/app/ddadca0cf491/core/media/ffmpeg.exe')

function sample(kind) {
  if (!['continuous','pause','cut','dark-before','dark-after','dark-cut','dark','flash','left','right'].includes(kind)) {
    throw new Error('Unknown scan boundary fixture')
  }
  const fps = 4, seam = 600 * fps, size = 96 * 54
  const [dim,lit] = kind.startsWith('dark') ? [4,14] : [35,85]
  const cut = seam + (kind === 'dark-before' ? -2 : kind === 'dark-after' ? 2 : 0)
  const frames = Buffer.alloc(620 * fps * size)
  for (let n = 0; n < 620 * fps; n++) {
    const inverted = n >= cut && (kind === 'cut' || kind.startsWith('dark-') || (kind === 'flash' && n < seam + 2))
    const moving = n >= 594 * fps && n < 606 * fps && kind !== 'flash' &&
      !(kind === 'pause' && n >= 599 * fps && n < 601 * fps) &&
      !(kind === 'left' && n >= seam) && !(kind === 'right' && n < seam)
    // A 13-frame cycle keeps the marker distinct at both 2- and 10-frame strides.
    const x = 8 + 6 * (n % 13)
    for (let y = 0; y < 54; y++) {
      const row = n * size + y * 96
      frames.fill(inverted ? lit : dim, row, row + 48)
      frames.fill(inverted ? dim : lit, row + 48, row + 96)
      if (moving && y >= 20 && y < 38) frames.fill(230, row + x, row + x + 8)
    }
  }
  return execFileSync(ffmpeg, ['-v','error','-nostdin','-f','rawvideo','-pixel_format','gray',
    '-video_size','96x54','-framerate',String(fps),'-i','pipe:0','-pix_fmt','yuv420p','-c:v','libx264',
    '-g','4','-bf','0','-movflags','frag_keyframe+empty_moov','-f','mp4','pipe:1'],
  {input:frames, windowsHide:true, timeout:15000})
}

module.exports = {sample}

// TEST-271. A synthetic central court and an independent strip of activity on its left.
'use strict'
const path = require('node:path')
const {execFileSync} = require('node:child_process')
const ffmpeg = path.resolve(__dirname, '../../out/app/ddadca0cf491/core/media/ffmpeg.exe')

function sample(kind) {
  if (!['mixed','inside','outside','single','cut','pan','still','seam','long','exposure'].includes(kind)) {
    throw new Error('Unknown court fixture')
  }
  const width = 384, height = 216
  const fps = kind === 'seam' || kind === 'long' ? 2 : 8
  const count = fps * (kind === 'seam' ? 124 : 14)
  // Repeat the 14-second raw sequence before encoding, keeping only 28 frames in memory.
  const loop = kind === 'long' ? ['-vf','loop=loop=-1:size=' + count + ':start=0,setpts=N/(' + fps + '*TB)',
    '-frames:v',String(610 * fps)] : []
  const frames = Buffer.alloc(width * height * count)
  for (let n = 0; n < count; n++) {
    const t = n / fps
    const surface = frames.subarray(n * width * height, (n + 1) * width * height)
    const fill = (x, y, w, h, value) => {
      for (let row = y; row < y + h; row++) {
        surface.fill(value, row * width + x, row * width + x + w)
      }
    }
    // Repeating courts allow a continuous camera translation without blank edges.
    // The central court covers [96,288) x [54,162), with the net at y=108.
    const offset = kind === 'pan' ? n * 4 : 0
    const cut = (kind === 'cut' && t >= 7) || (kind === 'seam' && t >= 120)
    const lift = kind === 'exposure' && Math.floor(t / 2) % 2 ? 40 : 0
    for (let y = 0; y < height; y++) {
      for (let x = 0; x < width; x++) {
        const u = (x + 96 + offset) % 192
        const line = y >= 54 && y < 162 && (u < 3 || u >= 189 || y < 57 || y >= 159 || Math.abs(y - 108) < 2)
        const gray = line ? 170 : (u < 96 ? 45 : 105) + (Math.floor(u / 32) % 2) * 12
        surface[y * width + x] = cut ? 190 - gray : gray + lift
      }
    }
    if (kind === 'mixed' || kind === 'outside' || kind === 'long') {
      // All interference ends 24 pixels before the selected court starts.
      fill(0, 0, 72, height, Math.floor(t * 2) % 2 ? 65 : 35)
      fill(12, 4 + (t * 80 % 160), 40, 48, 225)
    }
    const rally = (t >= 2 && t < 4) || (t >= 9 && t < 11)
    if (rally && ['mixed','inside','single'].includes(kind)) {
      const shift = 8 * (n % 16)
      fill(116 + shift, 122, 24, 24, 235)
      if (kind !== 'single') fill(244 - shift, 68, 24, 24, 215)
    }
  }
  return execFileSync(ffmpeg, ['-v','error','-nostdin','-f','rawvideo','-pixel_format','gray',
    '-video_size',width + 'x' + height,'-framerate',String(fps),'-i','pipe:0',...loop,'-pix_fmt','yuv420p',
    '-c:v','libx264','-g','8','-bf','0','-movflags','frag_keyframe+empty_moov','-f','mp4','pipe:1'],
  {input:frames, windowsHide:true, timeout:15000})
}

module.exports = {sample}

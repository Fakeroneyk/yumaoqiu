// TEST-269. Local silent H.264 fixtures, with known activity on a static field.
'use strict'
const path = require('node:path')
const {execFileSync} = require('node:child_process')
const ffmpeg = path.resolve(__dirname, '../../out/app/ddadca0cf491/core/media/ffmpeg.exe')

function sample(kind) {
  const lengths = {short:18, many:78, multi:248, joined:14, finish:228, session:156, twoGames:342,
    opening:90, brief:78, training:84, isolated:162}
  if (!Object.hasOwn(lengths,kind)) throw new Error('Unknown full scan fixture')
  const fps = 4, count = lengths[kind] * fps
  const frames = Buffer.alloc(96 * 54 * count)
  for (let n = 0; n < count; n++) {
    const t = n / fps
    // One event crosses the first 120 s boundary. Another is in the last 8 s.
    const moving = kind === 'multi'
      ? (t >= 2 && t < 4) || (t >= 114 && t < 126) || (t >= 138 && t < 140) || (t >= 242 && t < 244)
      : kind === 'joined' ? (t >= 2 && t < 5) || (t >= 6 && t < 9)
      // One opening rally, then three bursts after a long or short wait,
      // only two practice bursts, or one isolated event before a later group.
      : ['opening','brief','training','isolated'].includes(kind)
      ? (t<6 || (kind==='isolated' ? (t>=72 && t<78) || t>=144 : t>=(kind==='brief'?60:72))) &&
        t%6>=2 && t%6<4
      // TEST-285/303. After 21 rallies and a 90s break, two more
      // bursts (finish) or another full 21-rally sequence (twoGames).
      : (!['finish','twoGames'].includes(kind) || t < 126 || t >= 216) && t % 6 >= 2 && t % 6 < 4
    const x = 8 + 6 * (n % 13)
    for (let y = 0; y < 54; y++) {
      const row = (n * 54 + y) * 96
      frames.fill(35, row, row + 48)
      frames.fill(85, row + 48, row + 96)
      if (moving && y >= 20 && y < 38) frames.fill(230, row + x, row + x + 8)
    }
  }
  return execFileSync(ffmpeg, ['-v','error','-nostdin','-f','rawvideo','-pixel_format','gray',
    '-video_size','96x54','-framerate',String(fps),'-i','pipe:0','-pix_fmt','yuv420p','-c:v','libx264',
    '-g','4','-bf','0','-movflags','frag_keyframe+empty_moov','-f','mp4','pipe:1'],
  {input:frames, windowsHide:true, timeout:15000})
}

module.exports = {sample}

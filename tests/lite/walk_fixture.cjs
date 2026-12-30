// TEST-273. Local synthetic motion only. Idle actors stay on the court.
'use strict'
const path = require('node:path')
const {execFileSync} = require('node:child_process')
const ffmpeg = path.resolve(__dirname, '../../out/app/ddadca0cf491/core/media/ffmpeg.exe')
const W = 384, H = 216
const light = Buffer.from([246,235,185]), navy = Buffer.from([21,27,61])
const skin = Buffer.from([215,158,121]), red = Buffer.from([170,38,25])

function field() {
  const image = Buffer.alloc(W * H * 3)
  for (let y = 0; y < H; y++) {
    for (let x = 0; x < W; x++) {
      const inside = x >= 76 && x < 308 && y >= 43 && y < 173
      const line = inside && (x < 79 || x >= 305 || y < 46 || y >= 170 ||
        Math.abs(y - 108) < 2 || Math.abs(y - 80) < 1 || Math.abs(y - 136) < 1 ||
        (Math.abs(x - 192) < 1 && Math.abs(y - 108) > 28))
      const shade = ((x * 3 + y * 7) % 9) + (Math.floor(x / 29) % 2) * 8
      const rgb = line ? [195,215,200] : inside ? [41+shade,130+shade,97+shade] : [88+shade,64+shade,48+shade]
      image.set(rgb, (y * W + x) * 3)
    }
  }
  return image
}

function actor(image, x, y, stride, dark) {
  x = Math.round(x)
  y = Math.round(y)
  function box(dx,dy,w,h,color) {
    for (let j = 0; j < h; j++) {
      const start = 3 * ((y + dy + j) * W + x + dx)
      image.fill(color, start, start + w * 3)
    }
  }
  const shirt = dark ? navy : light
  const trim = dark ? light : red
  const swing = Math.round(stride * 6)
  for (const side of [-1,1]) {
    for (let i = 0; i < 14; i++) {
      const leg = Math.round(side * (3 + (4 + swing) * i / 13))
      const arm = Math.round(side * (8 + (4 - swing) * i / 13))
      box(leg-2,-16+i,5,1,i < 7 ? navy : skin)
      box(arm-2,-35+i,5,1,i < 7 ? shirt : skin)
    }
    box(side * (7+swing) - 4,-3,9,3,light)
  }
  box(-8,-36,17,17,shirt)
  box(-8,-33,17,3,trim)
  box(-7,-19,15,6,navy)
  box(-4,-44,9,8,skin)
  box(-4,-46,9,4,navy)
}

// Lateral reversals with shorter steps towards and away from the net.
function route(values, time) {
  const part = Math.min(values.length-1, Math.max(0,time*2))
  const i = Math.floor(part)
  return values[i] + ((values[i+1] ?? values[i]) - values[i]) * (part-i)
}

function sample(kind) {
  if (!['bridge','walk','diagonal','reverse','rally','same','short','occluded','seam',
    'turn','longTurn','twice','edges'].includes(kind)) {
    throw new Error('Unknown walk fixture')
  }
  const seam = kind === 'seam'
  const fps = seam ? 2 : 8, count = fps * (seam ? 124 : kind === 'twice' ? 24 : 16)
  const still = field()
  const frames = Buffer.allocUnsafe(still.length * count)
  for (let n = 0; n < count; n++) {
    const t = n / fps
    const image = frames.subarray(n * still.length, (n+1) * still.length)
    still.copy(image)
    const walking = ['walk','diagonal','reverse','bridge','seam','turn','longTurn','twice','edges'].includes(kind)
    let step = Math.min(1, Math.max(0, seam ? (t-116)/6 : (t-4)/7))
    // Same speed on the way back, either immediately or after a three-second rest.
    if (kind === 'turn' && t >= 7.5) step = Math.max(0, (11-t)/7)
    if (kind === 'longTurn' && t >= 9) step = Math.max(0, (14-t)/7)
    if (kind === 'twice' && t >= 14) step = Math.max(0, (21-t)/7)
    const base = walking ? 108 + 168 * (kind === 'reverse' ? 1-step : step) : 108
    const gait = walking && step > 0 && step < 1 ? Math.sin(2*Math.PI*1.3*t) : 0
    const solo = walking && kind !== 'bridge' && kind !== 'edges'
    const elapsed = t < 8 ? t-1.5 : t-11
    // At 2 Hz each short excursion gets one sample away and one back.
    const brief = kind === 'short' || kind === 'edges'
    const jump = kind === 'short' ? 1 : t < 8 ? 3.5 : 11.5
    const active = !solo && (brief ? t >= jump && t < jump+0.5 : elapsed >= 0 && elapsed < 2.5)
    const phase = brief ? 0.5 : elapsed
    const dx = active ? route([0,82,25,100,48,0],phase) : 0
    const dy = active ? route([0,6,2,11,4,0],phase) : 0
    const stride = active ? Math.cos(2*Math.PI*1.7*t) : gait
    const same = kind === 'same'
    if (!solo) {
      const shift = active ? route([0,42,92,18,68,0],phase) : 0
      actor(image, 276 - shift * (same ? 0.7 : 1), (same ? 167 : 103)-dy, -stride, true)
    }
    if (!(kind === 'occluded' && t >= 2.5 && t < 3)) {
      const feet = kind === 'diagonal' ? 166-67*step : 168-dy
      actor(image,base + dx * (base > 192 ? -1 : same ? 0.7 : 1),feet,stride,false)
    }
  }
  return execFileSync(ffmpeg, ['-v','error','-nostdin','-f','rawvideo','-pixel_format','rgb24',
    '-video_size',W+'x'+H,'-framerate',String(fps),'-i','pipe:0','-pix_fmt','yuv420p',
    '-c:v','libx264','-g','8','-bf','0','-movflags','frag_keyframe+empty_moov','-f','mp4','pipe:1'],
  {input:frames, maxBuffer:4*1024*1024, windowsHide:true, timeout:15000})
}

module.exports = {sample}

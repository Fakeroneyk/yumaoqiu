// TEST-275. Each half-second pose gives the near and far players' foot positions.
'use strict'
const path = require('node:path')
const {execFileSync} = require('node:child_process')
const ffmpeg = path.resolve(__dirname, '../../out/app/ddadca0cf491/core/media/ffmpeg.exe')
const width = 384, height = 216
const home = [130,160,242,94]
const original = [
  home, [192,154,268,101], [257,164,184,89], [199,153,124,96], [118,165,204,101],
  [172,157,263,88], [239,164,157,100], [188,151,114,94], home
]
const near = [
  ...original.slice(0,3), [136,165,261,99], [222,151,117,90], [280,159,193,101],
  ...original.slice(6)
]
const other = [
  home, [102,164,141,88], [174,152,116,98], [269,161,173,89], [195,154,259,94],
  [124,165,205,101], [190,156,276,90], [238,164,184,101], home
]

function court() {
  const image = Buffer.alloc(width * height * 3)
  for (let y = 0; y < height; y++) {
    for (let x = 0; x < width; x++) {
      const inside = x >= 76 && x < 308 && y >= 43 && y < 173
      const line = inside && (x < 79 || x >= 305 || y < 46 || y >= 170 || Math.abs(y-108) < 2 ||
        Math.abs(y-108) === 28 || (Math.abs(x-192) < 1 && Math.abs(y-108) > 28))
      const grain = (x + y*3) % 6 + (Math.floor(x/24) % 2)*9
      image.set(line ? [197,211,202] : inside ? [45+grain,133+grain,102+grain] :
        [84+grain,64+grain,50+grain], (y*width+x)*3)
    }
  }
  return image
}

const white = Buffer.from([235,232,195]), navy = Buffer.from([14,23,61])
const red = Buffer.from([203,61,31]), skin = Buffer.from([214,155,115])
function player(image, x, y, stride, far) {
  function fill(dx,dy,w,h,color) {
    for (let i = 0; i < h; i++) {
      const start = ((y+dy+i)*width + x+dx)*3
      image.fill(color, start, start+w*3)
    }
  }
  const jersey = far ? navy : white
  for (const side of [-1,1]) {
    for (let i = 0; i < 13; i++) {
      fill(side*Math.round(3+(4+stride)*i/12)-2,-15+i,5,1,i<6 ? navy : skin)
      fill(side*Math.round(8+(4-stride)*i/12)-2,-34+i,5,1,i<6 ? jersey : skin)
    }
    fill(side*(7+stride)-4,-3,9,3,white)
  }
  fill(-7,-19,15,6,navy)
  fill(-8,-35,17,16,jersey)
  fill(-8,-32,17,3,far ? white : red)
  fill(-4,-42,9,7,skin)
  fill(-4,-44,9,4,navy)
}

function sample(kind) {
  if (!['exact','offset','light','near','reverse','other','triple','chain','seam','still','short','interval'].includes(kind)) {
    throw new Error('Unknown replay fixture')
  }
  const seam = kind === 'seam'
  const interval = kind === 'interval'
  const fps = seam || interval ? 4 : 8
  const count = fps * (kind === 'triple' || kind === 'chain' || interval ? 24 : 16)
  const field = court()
  const frames = Buffer.allocUnsafe(field.length * count)
  for (let n = 0; n < count; n++) {
    const image = frames.subarray(n * field.length,(n+1) * field.length)
    field.copy(image)
    const t = n / fps
    const second = t >= 8 && t < 16
    const start = Math.floor(t / 8)*8 + 2 + (second && kind === 'offset' ? 0.25 : 0)
    const route = second && kind === 'near' ? near :
      ((second && (kind === 'other' || kind === 'triple')) || (interval && t>=16)) ? other : original
    // Repeat the same interpolated poses, including the phase of the arms and legs.
    const phase = kind === 'still' ? 0 : Math.min(8, Math.max(0,(t-start)*(kind === 'short' ? 8 : 2)))
    const pos = second && kind === 'reverse' ? 8-phase : phase
    const i = Math.min(7, Math.floor(pos))
    const [x,y,u,v] = route[i].map((a,j)=>Math.round(a + (route[i+1][j]-a)*(pos-i)))
    const stride = Math.round(5 * Math.sin(pos * Math.PI * 0.75))
    player(image,x,y,stride,false)
    player(image,u,v,-stride,true)
    if (second && kind === 'light') {
      for (let k = 0; k < image.length; k++) image[k] += 18
    }
  }
  // A cloned opening holds the original poses until 118 s without a long raw buffer.
  // Hold the court for 64 seconds before the third rally.
  const pad = interval ? ['-vf','setpts=PTS+64/TB*floor(T/16)','-fps_mode','cfr'] :
    seam ? ['-vf','tpad=start_mode=clone:start=' + 116*fps] : []
  return execFileSync(ffmpeg, ['-v','error','-nostdin','-f','rawvideo','-pixel_format','rgb24',
    '-video_size',width+'x'+height,'-framerate',String(fps),'-i','pipe:0',...pad,'-pix_fmt','yuv420p',
    '-c:v','libx264','-g','8','-bf','0','-movflags','frag_keyframe+empty_moov','-f','mp4','pipe:1'],
  {input:frames, maxBuffer:4*1024*1024, windowsHide:true, timeout:15000})
}

module.exports = {sample}

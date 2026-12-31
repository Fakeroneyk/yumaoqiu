// TEST-293. Coordinates below use the scanner's 96 x 54 grid, rendered at 2x.
'use strict'
const path = require('node:path')
const {execFileSync} = require('node:child_process')
const ffmpeg = path.resolve(__dirname, '../../out/app/ddadca0cf491/core/media/ffmpeg.exe')
const width = 192, height = 108, fps = 4

// Half-second poses, near and far players. Both routes meet at [32,62].
const before = [[32,62],[48,47],[64,30],[50,42],[35,55],[46,66],[62,48],[49,32]]
const after = [[32,62],[44,39],[65,52],[53,65],[29,45],[47,28],[60,40],[43,51]]
function pose(step, kind) {
  const start = kind === 'brief' ? 37 : 34
  const end = kind === 'brief' ? 39 : ['continuous','edge'].includes(kind) ? start : 42
  if (step >= start && step <= end) {
    const k = step - start
    const dx = kind === 'walk' ? 4*k : kind === 'turn' ? 6*Math.min(k,8-k) : 0
    const hand = dx || kind === 'turn' ? 0 : [0,1,-1,2,-1,1,-2,1,0][k]
    return [32+dx,62,0,hand]
  }
  const i = ((step < start ? step-start : step-end) % 8 + 8) % 8
  const [near,far] = (step < start ? before : after)[i]
  return [near,far,[0,-2,1,-1][i%4],i%2 ? 1 : -1]
}

function sample(kind) {
  if (!['break','continuous','brief','edge','cut','light','walk','turn','seam'].includes(kind)) {
    throw new Error('Unknown valley fixture')
  }
  const field = Buffer.alloc(width*height)
  for (let y=0; y<height; y++) {
    for (let x=0; x<width; x++) {
      const court = x>=40 && x<152 && y>=14 && y<94
      const line = court && (x<42 || x>=150 || y<16 || y>=92 || Math.abs(y-54)<2 ||
        Math.abs(y-54)===21 || (x===96 && Math.abs(y-54)>21))
      field[y*width+x] = line ? 176 : (court ? 115 : 56) + 7*(Math.floor(x/24)%2)
    }
  }
  const frames = Buffer.allocUnsafe(field.length*40*fps)
  for (let n=0; n<40*fps; n++) {
    const t=n/fps, step=Math.floor(2*t)
    const image=frames.subarray(n*field.length,(n+1)*field.length)
    field.copy(image)
    if (kind==='cut' && t>=19) {
      for (let i=0; i<image.length; i++) image[i]=218-image[i]
    }
    function box(x,y,w,h,value) {
      const left=Math.round(2*x), top=Math.round(2*y)
      for (let j=top; j<top+2*h; j++) image.fill(value,j*width+left,j*width+left+2*w)
    }
    function player(x,y,shirt,hand) {
      box(x-1.5,y-13,3,3,191)
      box(x-1.5,y-13,3,1,22)
      box(x-3,y-10,6,6,shirt)
      box(x-4,y-9,1,4,191)
      box(x+3,y-9,3,1,191)
      box(x+5,y-10+hand,1,3,216)
      box(x-3,y-4,6,1,24)
      for (const side of [-1,1]) {
        box(x+side*2-1,y-3,2,3,191)
        box(x+side*2-1.5,y-1,3,1,216)
      }
    }
    const a=pose(step,kind), b=pose(step+1,kind)
    const [near,far,depth,hand]=a.map((v,i)=>v+(b[i]-v)*(2*t-step))
    player(near,41+depth,224,hand)
    player(far,23-depth,22,-hand)

    if (kind==='edge') {
      // A large drop in the outer strips while both players keep moving.
      const y=t>=17 && t<=21 ? 4 : 4+21*(step%2)
      box(1,y,10,18,216)
      box(85,29-y+4,10,18,216)
    } else if (kind!=='walk' && kind!=='turn') {
      // Two disjoint 4 x 4 positions contribute 32 changed pixels out of 5184.
      // Between 17 and 21 s, only this distraction and the hands move.
      box(4,19+6*(step%2),4,4,216)
    }
    if (kind==='light' && t>=17 && t<21 && step%2) {
      for (let i=0; i<image.length; i++) image[i]+=24
    }
  }
  // Clone the opening so 17–21 s becomes 118–122 s without buffering 141 s.
  const pad=kind==='seam' ? ['-vf','tpad=start_mode=clone:start='+101*fps] : []
  return execFileSync(ffmpeg, ['-v','error','-nostdin','-f','rawvideo','-pixel_format','gray',
    '-video_size',width+'x'+height,'-framerate',String(fps),'-i','pipe:0',...pad,'-pix_fmt','yuv420p',
    '-c:v','libx264','-g','8','-bf','0','-movflags','frag_keyframe+empty_moov','-f','mp4','pipe:1'],
  {input:frames, maxBuffer:4*1024*1024, windowsHide:true, timeout:15000})
}

module.exports = {sample}

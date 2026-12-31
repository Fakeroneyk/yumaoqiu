// TEST-297. Draw in the scanner's 96 x 54 coordinates at twice the resolution.
'use strict'
const path = require('node:path')
const {execFileSync} = require('node:child_process')
const ffmpeg = path.resolve(__dirname, '../../out/app/ddadca0cf491/core/media/ffmpeg.exe')
const width = 192, height = 108, fps = 4

// Half-second foot positions. The neighbouring player keeps moving even
// while both central players stop. Its entire silhouette stays in x < 17.
const near = [32,45,58,66,50,35,48,62,44,28,40]
const far = [61,47,30,40,53,65,52,31,43,58,40]
const side = [16,32,49,29,14,34,48,31]
function pose(step, pauses, solo) {
  let i = step
  for (const [start,end] of pauses) i -= Math.max(0, Math.min(step,end*2)-start*2)
  const j = i % near.length
  const depth = [0,-1,2,-2][i%4]
  // Keep solo changes in the lower left only.
  const x = solo ? [29,41,30,40][i%4] : near[j]
  return [x,42+depth,solo ? 61 : far[j],solo ? 22 : 22-depth,side[step%side.length]]
}

function sample(kind) {
  if (!['pause','mirror','brief','continuous','light','cut','solo','seam','twice'].includes(kind)) {
    throw new Error('Unknown sideline fixture')
  }
  const pauses = kind==='continuous' ? [] : kind==='brief' ? [[19,20]] :
    kind==='twice' ? [[9,14],[25,30]] : [[17,22]]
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
    if (kind==='cut' && t>=19.5) {
      for (let i=0; i<image.length; i++) image[i]=218-image[i]
    }
    function box(x,y,w,h,value) {
      const left=Math.round(2*x), top=Math.round(2*y)
      for (let j=top; j<top+2*h; j++) image.fill(value,j*width+left,j*width+left+2*w)
    }
    function player(x,y,shirt) {
      box(x-1.5,y-13,3,3,191)
      box(x-1.5,y-13,3,1,22)
      box(x-3,y-10,6,6,shirt)
      box(x-4,y-9,1,4,191)
      box(x+3,y-9,3,1,191)
      box(x+5,y-10,1,3,216)
      box(x-3,y-4,6,1,20)
      for (const foot of [-2,2]) {
        box(x+foot-1,y-3,2,3,191)
        box(x+foot-1.5,y-1,3,1,216)
      }
    }
    const a=pose(step,pauses,kind==='solo'), b=pose(step+1,pauses,kind==='solo')
    const [x,y,u,v,z]=a.map((value,i)=>value+(b[i]-value)*(2*t-step))
    player(x,y,224)
    player(u,v,22)
    // Two non-overlapping silhouettes per half second, about 150 changed pixels.
    player(8,z,211)
    if (kind==='light' && t>=19.5) {
      for (let i=0; i<image.length; i++) image[i]+=30
    }
  }
  // The seam case pauses at 117–122 s. No long uncompressed buffer is needed.
  const filter = kind==='seam' ? ['-vf','tpad=start_mode=clone:start='+100*fps] :
    kind==='mirror' ? ['-vf','hflip'] : []
  return execFileSync(ffmpeg, ['-v','error','-nostdin','-f','rawvideo','-pixel_format','gray',
    '-video_size',width+'x'+height,'-framerate',String(fps),'-i','pipe:0',...filter,'-pix_fmt','yuv420p',
    '-c:v','libx264','-g','8','-bf','0','-movflags','frag_keyframe+empty_moov','-f','mp4','pipe:1'],
  {input:frames, maxBuffer:4*1024*1024, windowsHide:true, timeout:15000})
}

module.exports = {sample}

// TEST-281. Compare equal-length gaps in a silent local video, at the
// same camera position and cadence. Positions are in the scan's 96x54 grid.
'use strict'
const path = require('node:path')
const {execFileSync} = require('node:child_process')
const ffmpeg = path.resolve(__dirname, '../../out/app/ddadca0cf491/core/media/ffmpeg.exe')

function sample(kind) {
  if (!['slow','mirror','still','turn','away','cut','light','long','repeat','seam','halt','switch'].includes(kind)) {
    throw new Error('Unknown gap fixture')
  }
  const fps=8, frames=Buffer.alloc(192*108*fps*14)
  const lead=kind==='repeat' ? [10,22,35,17,38,29,10] : [10,23,14,31,24,29,34]
  const gap=kind==='long' ? 8 : 4
  const coast=Array.from({length:gap},(_,i)=> {
    if (kind==='turn') return [1,2,1,0][i]
    if (kind==='halt') return [1,2,2,3][i]
    return ['still','repeat','away'].includes(kind) ? 0 : i+1
  })
  const follow=kind==='repeat' ? lead : [lead.at(-1)+coast.at(-1),43,49,36,51,65,58]
  const positions=lead.concat(coast.map(x=>lead.at(-1)+x),follow.slice(1))
  for (let n=0; n<fps*14; n++) {
    const t=n/fps
    const phase=Math.min(positions.length-1,Math.max(0,(t-2)*2))
    const i=Math.floor(phase)
    const x=Math.round(2*(positions[i]+(phase-i)*((positions[i+1]??positions[i])-positions[i])))
    const start=kind==='mirror' ? 192-x-12 : x
    for (let y=0; y<108; y++) {
      const p=(n*108+y)*192
      const swap=kind==='cut' && t>=6, shift=kind==='light' && t>=6 ? 18 : 0
      frames.fill(swap?100:36+shift,p,p+96)
      frames.fill(swap?36:100+shift,p+96,p+192)
      const top=kind==='switch' && t>=7.5 ? 66 : 36
      if (y>=top && y<top+20) frames.fill(222,p+start,p+start+12)
      if (kind==='away' && y>76 && y<=96) {
        const other=138+Math.round(4*Math.max(0,Math.min(2,t-5)))
        frames.fill(217,p+other,p+other+12)
      }
    }
  }
  const pad=kind==='seam'?['-vf','tpad=start_mode=clone:start='+114*fps]:[]
  return execFileSync(ffmpeg, ['-v','error','-nostdin','-f','rawvideo','-pixel_format','gray',
    '-video_size','192x108','-framerate',String(fps),'-i','pipe:0',...pad,'-pix_fmt','yuv420p',
    '-c:v','libx264','-g','8','-bf','0','-movflags','frag_keyframe+empty_moov','-f','mp4','pipe:1'],
  {input:frames, windowsHide:true,timeout:15000})
}

module.exports={sample}

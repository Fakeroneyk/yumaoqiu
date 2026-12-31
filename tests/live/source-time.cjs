// TEST-331. Encoded frame markers are synthetic, never user video.
'use strict'
const assert=require('node:assert/strict')
const path=require('node:path')
const {execFileSync}=require('node:child_process')
const {chromium}=require('playwright')
const ffmpeg=path.resolve(__dirname,'../../out/app/ddadca0cf491/core/media/ffmpeg.exe')
function clip(rate) {
  const w=320,h=180,frames=Buffer.alloc(w*h*60,32)
  for(let n=0;n<60;n++) for(let y=40;y<70;y++) {
    const i=(n*h+y)*w+10+n*5
    frames.fill(225,i,i+4)
  }
  const buffer=execFileSync(ffmpeg,['-v','error','-nostdin','-f','rawvideo','-pixel_format','gray',
    '-video_size','320x180','-framerate',String(rate),'-i','pipe:0','-an','-pix_fmt','yuv420p',
    '-c:v','libx264','-preset','ultrafast','-crf','8','-g','25','-bf','0',
    '-movflags','frag_keyframe+empty_moov','-f','mp4','pipe:1'],
    {input:frames,maxBuffer:4*1024*1024,windowsHide:true,timeout:20000})
  return {name:'markers.mp4',mimeType:'video/mp4',buffer}
}
async function run() {
  const browser=await chromium.launch({channel:'msedge',headless:true,
    args:['--disable-background-networking','--disable-sync','--host-resolver-rules=MAP * ~NOTFOUND']})
  try {
    const page=await browser.newPage({offline:true,serviceWorkers:'block',acceptDownloads:false})
    await page.setContent('<input type="file">')
    for(const rate of [25,30,60]) {
      await page.locator('input').setInputFiles(clip(rate))
      const summary=await page.evaluate(async rate=>{
        const v=document.createElement('video')
        const c=new OffscreenCanvas(320,180),ctx=c.getContext('2d',{willReadFrequently:true})
        const ready=k=>new Promise((resolve,reject)=>{
          v.addEventListener(k,resolve,{once:true})
          v.onerror=()=>reject(Error('media'))
        })
        const loaded=ready('loadeddata')
        v.src=URL.createObjectURL(document.querySelector('input').files[0])
        await loaded
        let checked=0,duplicates=0,wrong=0,misaligned=0,last=-1,maxUs=0
        for(const tick of [0,1,2,17,17.02,17.25,17.6,19.5,22,36,36.2,37,48,55,59,4,2,0]) {
          const at=ready('seeked')
          v.currentTime=tick/rate
          await at
          const f=new VideoFrame(v)
          const bitmap=await createImageBitmap(f)
          ctx.drawImage(bitmap,0,0)
          bitmap.close()
          const row=ctx.getImageData(0,50,320,1).data
          const x=row.findIndex((p,i)=>i%4===0 && p>150)/4
          const n=(x-10)/5
          if(n!==Math.round(n) || n<0 || Math.round(f.timestamp*rate/1e6)!==n) wrong++
          if(Math.abs(n-tick)>1.01) misaligned++
          if(f.timestamp===last) duplicates++
          last=f.timestamp
          maxUs=Math.max(maxUs,Math.abs(f.timestamp-n*1e6/rate))
          checked++
          f.close()
        }
        URL.revokeObjectURL(v.src)
        return {checked,duplicates,wrong,misaligned,maxUs}
      },rate)
      console.log(rate,JSON.stringify(summary))
      assert.equal(summary.wrong+summary.misaligned,0)
      assert(summary.duplicates>=2 && summary.maxUs<2)
    }
  } finally {await browser.close()}
}
run().catch(e=>{console.error(e);process.exitCode=1})

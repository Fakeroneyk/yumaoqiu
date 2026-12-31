// TEST-345. Synthetic, memory-only 4K H.264. The sole injected fault is one
// failed VideoFrame transfer per lane. Workers and all their replies are real.
'use strict'
const assert=require('node:assert/strict')
const path=require('node:path')
const {execFileSync}=require('node:child_process')
const {pathToFileURL}=require('node:url')
const {chromium}=require('playwright')
const ffmpeg=path.resolve(__dirname,'../../out/app/ddadca0cf491/core/media/ffmpeg.exe')

function movie(moving) {
  const count=moving?115:40,raw=Buffer.alloc(480*270*count,32)
  // Centre x = 212 + 24*n in the original 3840-pixel plane. 25 fps => 600 px/s.
  if(moving) for(let n=0;n<count;n++) for(let y=132;y<137;y++) {
    const start=(270*n+y)*480+24+3*n
    raw.fill(248,start,start+5)
  }
  const buffer=execFileSync(ffmpeg,['-v','error','-nostdin','-f','rawvideo','-pixel_format','gray',
    '-video_size','480x270','-framerate','25','-i','pipe:0','-an','-vf','scale=3840:2160:flags=neighbor',
    '-pix_fmt','yuv420p','-c:v','libx264','-preset','ultrafast','-threads','4','-crf','10',
    '-g','25','-bf','0','-movflags','frag_keyframe+empty_moov','-f','mp4','pipe:1'],
  {input:raw,windowsHide:true,timeout:45000,maxBuffer:6*1024*1024})
  return {name:moving?'moving.mp4':'empty.mp4',mimeType:'video/mp4',buffer}
}

function monitor(fallback) {
  const lane=()=>({direct:0,bitmap:0,rejected:0,closed:0,replies:[0,0],paths:[0,0],newFileDirect:0})
  const log=window.uhd={pose:lane(),shuttle:lane(),errors:[]}
  const error=tag=>{if(log.errors.length<8) log.errors.push(tag)}
  window.Worker=class extends Worker {
    constructor(...args) {
      super(...args)
      this.addEventListener('message',({data:d})=>{
        if(!this.channel || !d?.seq) return
        const job=this.job
        this.job=null
        if(!job || d.seq!==job.seq || d.epoch!==job.epoch || d.failed || d.retryBitmap)
          return error('frame reply')
        const stats=log[this.channel]
        if(this.channel==='pose' ? !Array.isArray(d.poses) : !d.ball) return error('lane reply')
        if(job.newFileDirect) stats.newFileDirect++
        if(job.slot<0) return
        stats.replies[job.slot]++
        if(d.ball?.trail.length>=2) {
          const p=d.ball.trail.at(-1)
          if(job.direct && (Math.abs(p.t-job.pts/1000)>.01 || Math.abs(p.x*3840-(212+.6*p.t))>5))
            error('source position')
          stats.paths[job.slot]++
        }
      })
    }
    postMessage(d,...args) {
      if(d.kind==='pose' || d.kind==='shuttle') this.channel=d.kind
      if(!d.frame || !this.channel) return super.postMessage(d,...args)
      const f=d.frame,v=document.getElementById('video'),stats=log[this.channel]
      const direct=f instanceof VideoFrame
      const moving=document.getElementById('name').textContent==='moving.mp4'
      if(d.direct!==direct || (!direct && !(f instanceof ImageBitmap)) ||
          !(args[0]?.transfer??args[0])?.includes(f)) error('transport')
      if((f.displayWidth??f.width)!==3840 || (f.displayHeight??f.height)!==2160) error('dimensions')
      if(this.job) error('parallel frames')
      if(direct) {
        if(v.paused || Math.abs(f.timestamp-d.ms*1000)>50000) error('direct clock')
        if(moving && fallback && !stats.rejected) {
          stats.rejected++
          queueMicrotask(()=>{if(!f.codedWidth) stats.closed++})
          throw new DOMException('TEST-345 unsupported transfer','DataCloneError')
        }
        if(moving) stats.direct++
      } else if(moving) stats.bitmap++
      const slot=moving && !v.paused && direct!==fallback && (!fallback || stats.rejected)
        ? (v.playbackRate===1?0:1) : -1
      this.job={seq:d.seq,epoch:d.epoch,slot,direct,pts:direct?f.timestamp:null,
        newFileDirect:!moving && !v.paused && direct}
      return super.postMessage(d,...args)
    }
  }
}

// Screen-space span includes the marker, so require a path much longer than
// a dot. Undo the player's letterbox transform before checking source pixels.
async function sample({duration,rate}) {
  const $=id=>document.getElementById(id),v=$('video'),c=$('overlay')
  const start=performance.now(),t=v.currentTime,rows=[]
  let last=-1
  while(performance.now()-start<12000) {
    await new Promise(requestAnimationFrame)
    if(v.paused!==(rate===0) || (rate && v.playbackRate!==rate) ||
      (!rate && Math.abs(v.currentTime-t)>.002)) throw Error('unexpected playback change')
    if($('playerCount').textContent!=='0') throw Error('unexpected person')
    const elapsed=rate?v.currentTime-t:(performance.now()-start)/1000
    const tick=Number(c.dataset.ballFrames)
    if(!rate || tick!==last) {
      last=tick
      const k=Math.min(c.width/3840,c.height/2160)
      const line=c.getContext('2d').getImageData(0,Math.round(c.height/2-4*k)-5,c.width,11).data
      let left=c.width,right=-1
      for(let i=3;i<line.length;i+=4) if(line[i]>40) {
        const x=(i>>2)%c.width
        left=Math.min(left,x)
        right=Math.max(right,x)
      }
      const speed=$('speedValue').textContent
      if($('hud').hidden!==(speed==='—') || $('velocity').textContent!==speed) throw Error('speed display')
      rows.push({t:v.currentTime,left:(left-c.width/2)/k+1920,right:(right-c.width/2)/k+1920,
        span:right<0?0:(right-left+1)/k,speed})
    }
    if(elapsed>=duration && rows.length>=3) return rows
  }
  throw Error('insufficient video observations')
}

async function exercise(page,url,moving,blank,fallback) {
  const $=id=>page.locator('#'+id),mode=fallback?'fallback':'direct'
  await page.addInitScript(monitor,fallback)
  await page.goto(url)
  async function open(clip) {
    const old=await $('video').evaluate(v=>v.currentSrc)
    await $('file').setInputFiles(clip)
    await page.waitForFunction(old=>{
      const $=id=>document.getElementById(id),v=$('video'),data=$('overlay').dataset
      return v.currentSrc && v.currentSrc!==old && v.paused && !v.seeking && v.readyState>=2 &&
        v.videoWidth===3840 && v.videoHeight===2160 && $('poseState').dataset.state==='ready' &&
        +data.poseFrames>0 && +data.ballFrames>0
    },old,{timeout:60000})
  }
  async function play(rate) {
    await $('rate').selectOption(String(rate))
    await $('play').click()
    await page.waitForFunction(()=>!document.getElementById('video').paused)
  }
  const read=(duration,rate)=>page.evaluate(sample,{duration,rate})
  const quiet=rows=>assert(rows.every(r=>!r.span && r.speed==='—'),'stale speed or trail')
  await open(moving)
  for(const rate of [1,.5]) {
    await play(rate)
    const rows=await read(rate===1?1.5:1.15,rate)
    const visible=rows.filter(r=>r.speed!=='—')
    const speeds=visible.map(r=>Number(r.speed)).sort((a,b)=>a-b)
    assert(speeds.length>=4 && speeds.every(Number.isFinite),'missing speeds')
    const median=speeds[Math.floor(speeds.length/2)]
    assert(Math.abs(median-600)<=30 && speeds.filter(s=>Math.abs(s-600)<=60).length>=.7*speeds.length,
      JSON.stringify({mode,rate,median,speeds}))
    assert(visible.some(r=>r.span>100 && Math.abs(r.right-(212+600*r.t))<185),'no aligned trail')
    if(rate===.5) assert(rows.every(r=>!r.span || r.left>1580),'trail crossed seek')
    console.log('PASS',mode,rate+'x',median,'source px/s',speeds.length,'observations')
    if(rate===1) {
      await $('play').click()
      await $('video').evaluate(v=>{v.currentTime=2.4})
      await page.waitForFunction(()=>{
        const v=document.getElementById('video')
        return v.paused && !v.seeking && Math.abs(v.currentTime-2.4)<.002
      })
      quiet(await read(.3,0))
    }
  }
  // Replace a playing movie with a stationary blank, leaving both layers on.
  await open(blank)
  quiet(await read(.3,0))
  await play(1)
  quiet(await read(.65,1))
  await $('play').click()
  const log=await page.evaluate(()=>window.uhd)
  assert.deepEqual(log.errors,[])
  for(const lane of [log.pose,log.shuttle]) {
    assert.equal(lane.rejected,Number(fallback))
    assert.equal(lane.closed,lane.rejected)
    assert.equal(lane.direct===0,fallback)
    assert(lane.bitmap>0 && lane.replies.every(n=>n>=2),JSON.stringify(lane))
    assert(lane.newFileDirect>0,'expected direct VideoFrame replies again after replacement')
  }
  assert(log.shuttle.paths.every(n=>n>=3))
  console.log('PASS',mode,'real worker replies, paused seek, blank replacement',JSON.stringify(log))
}

async function run() {
  assert.equal(process.argv.length,3,'node tests/live/uhd.cjs PAGE')
  const url=pathToFileURL(path.resolve(process.argv[2])).href
  const moving=movie(true),blank=movie(false)
  const browser=await chromium.launch({channel:'msedge',headless:true,
    args:['--disable-background-networking','--disable-sync','--host-resolver-rules=MAP * ~NOTFOUND']})
  try {
    const ctx=await browser.newContext({offline:true,serviceWorkers:'block',acceptDownloads:false,
      viewport:{width:1366,height:900}})
    const errors=[]
    await ctx.route('**/*',route=>{
      const src=route.request().url()
      if(src===url || /^(blob|data):/.test(src)) return route.continue()
      errors.push(new URL(src).protocol)
      return route.abort()
    })
    for(const fallback of [false,true]) {
      const page=await ctx.newPage()
      page.on('pageerror',e=>errors.push(e.message))
      page.on('websocket',()=>errors.push('unexpected websocket'))
      try {await exercise(page,url,moving,blank,fallback)} finally {await page.close()}
    }
    assert.deepEqual(errors,[])
  } finally {await browser.close()}
}
run().catch(e=>{console.error(e);process.exitCode=1})

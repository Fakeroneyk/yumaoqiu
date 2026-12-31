// TEST-313. Exercise the single page with real local H.264 decoding and its own workers.
'use strict'
const assert = require('node:assert/strict')
const path = require('node:path')
const {execFileSync} = require('node:child_process')
const {pathToFileURL} = require('node:url')
const {chromium} = require('playwright')
const ffmpeg = path.resolve(__dirname,'../../out/app/ddadca0cf491/core/media/ffmpeg.exe')

function clip(moving) {
  const frames = Buffer.alloc(640*360*180,32)
  if (moving) for (let n=0;n<180;n++) {
    for (let y=177;y<184;y++) {
      const i = (360*n+y)*640+44+3*n
      frames.fill(248,i,i+7)
    }
  }
  const buffer = execFileSync(ffmpeg,['-v','error','-nostdin','-f','rawvideo','-pixel_format','gray',
    '-video_size','640x360','-framerate','30','-i','pipe:0','-an','-pix_fmt','yuv420p',
    '-c:v','libx264','-preset','ultrafast','-crf','10','-g','30','-bf','0',
    '-movflags','frag_keyframe+empty_moov','-f','mp4','pipe:1'],
  {input:frames,maxBuffer:4*1024*1024,windowsHide:true,timeout:20000})
  return {name:moving?'shuttle.mp4':'empty.mp4',mimeType:'video/mp4',buffer}
}

async function run() {
  assert(process.argv[2],'node tests/live/player.cjs <standalone.html>')
  const url = pathToFileURL(path.resolve(process.argv[2])).href
  const moving = clip(true), blank = clip(false)
  const browser = await chromium.launch({channel:'msedge',headless:true,
    args:['--disable-background-networking','--disable-sync','--host-resolver-rules=MAP * ~NOTFOUND']})
  try {
    const ctx = await browser.newContext({serviceWorkers:'block',offline:true,viewport:{width:1366,height:900}})
    const errors = []
    await ctx.route('**/*',route=>{
      const src = route.request().url()
      if (src===url || /^(blob|data):/.test(src)) return route.continue()
      errors.push('unexpected request '+new URL(src).protocol)
      return route.abort()
    })
    const page = await ctx.newPage()
    page.on('pageerror',e=>errors.push(e.message))
    page.on('websocket',()=>errors.push('unexpected websocket'))
    page.setDefaultTimeout(20000)
    const $ = id => page.locator('#'+id)
    const video = $('video')
    const layers = ['bones','trail','speed','analysis']
    const check = async off=>{
      for (const id of layers) assert.equal(await $(id).isChecked(),id!==off,id)
    }
    const toggle = async (id,off)=>{
      await $(id).click()
      await check(off)
    }
    const open = async clip=>{
      const old = await video.evaluate(v=>v.currentSrc)
      await $('file').setInputFiles(clip)
      await page.waitForFunction(old=>{
        const v = document.querySelector('#video')
        return v.currentSrc && v.currentSrc!==old && v.readyState>=2 && !v.seeking
      },old)
      assert(await video.evaluate(v=>v.paused && v.videoWidth===640 && v.videoHeight===360 &&
        Math.abs(v.duration-6)<.05 && v.currentTime<.1),'expected a paused six-second clip')
      await page.waitForFunction(()=>document.querySelector('#poseState').dataset.state==='ready',null,{timeout:60000})
    }
    async function play(rate) {
      await $('rate').selectOption(String(rate))
      await $('play').click()
      await page.waitForFunction(()=>!document.querySelector('#video').paused)
      assert.equal(await video.evaluate(v=>v.playbackRate),rate)
    }
    async function pause() {
      await $('play').click()
      await page.waitForFunction(()=>document.querySelector('#video').paused)
    }
    async function seek(t) {
      await video.evaluate((v,t)=>{v.currentTime=t},t)
      await page.waitForFunction(t=>{
        const v = document.querySelector('#video')
        return v.paused && !v.seeking && v.readyState>=2 && Math.abs(v.currentTime-t)<.04
      },t)
    }

    // Read only the visible UI. Use media time while playing and wall time while paused,
    // including enough frames to reveal a late message from a previous seek or clip.
    async function sample(duration,paused=false) {
      const rows = await page.evaluate(async ({duration,paused})=>{
        const el = id=>document.getElementById(id)
        const v = el('video'), overlay = el('overlay'), value = el('speedValue')
        const canvas = document.createElement('canvas')
        canvas.width=160; canvas.height=90
        const ctx = canvas.getContext('2d',{willReadFrequently:true})
        const rows = [], start = performance.now(), t = v.currentTime
        let next = 0
        while (performance.now()-start<8000) {
          await new Promise(requestAnimationFrame)
          const elapsed = paused ? (performance.now()-start)/1000 : v.currentTime-t
          if (v.paused!==paused || (paused && Math.abs(v.currentTime-t)>.01)) throw Error('playback changed')
          if (elapsed<next) continue
          next=elapsed+.04
          ctx.clearRect(0,0,160,90)
          if (overlay.width && overlay.height) ctx.drawImage(overlay,0,0,160,90)
          const pixels = ctx.getImageData(0,0,160,90).data
          let left = 160, right = -1
          for (let i=3;i<pixels.length;i+=4) if (pixels[i]) {
            const x = (i>>2)%160
            left=Math.min(left,x); right=Math.max(right,x)
          }
          const speed = value.getClientRects().length ? value.textContent.trim() : '—'
          rows.push({left,right,speed,count:el('playerCount').textContent.trim(),time:v.currentTime})
          // A background delay can consume the whole paused interval before
          // the first paint. Keep the minimum duration AND sample count.
          if (elapsed>=duration && (!paused || rows.length>=3)) return rows
        }
        throw Error('video stalled')
      },{duration,paused})
      assert(rows.length>=3,'too few samples')
      assert(rows.every(r=>r.count==='0'),'unexpected player')
      return rows
    }
    function noBall(rows) {
      assert(rows.every(r=>r.right<0 && r.speed==='—'),'stale trail or speed')
    }
    function speed(rows,rate) {
      const values = rows.map(r=>r.speed).filter(s=>s!=='—').map(Number).sort((a,b)=>a-b)
      assert(values.length>=3 && values.every(Number.isFinite),'missing numeric speeds')
      const median = values[Math.floor(values.length/2)]
      assert(Math.abs(median-90)<=10,'expected 90 px/s, got '+median)
      assert(values.filter(v=>Math.abs(v-90)<=15).length>=values.length*.7,'unstable speeds')
      console.log('PASS',rate+'x',median,'px/s',values.length,'samples')
    }

    await page.goto(url)
    await open(moving)
    await check()
    for (const id of ['bones','analysis']) {
      await toggle(id,id)
      await toggle(id)
    }
    await play(1)
    const normal = await sample(1.15)
    speed(normal,1)
    assert(normal.some(r=>r.right>=0 && Math.abs(r.right*4-(47.5+90*r.time))<28),'no aligned shuttle mark')
    await pause()
    await seek(3.3)
    noBall(await sample(.3,true))
    // BUG-503. Even a window shorter than one sample interval must collect
    // three observations before it can claim that the overlay stayed clear.
    noBall(await sample(.01,true))
    await play(.5)
    const half = await sample(.9)
    speed(half,.5)
    assert(half.some(r=>r.right>=0) && half.every(r=>r.left*4>295),'trail crossed seek')
    await pause()
    await seek(.2)
    await toggle('trail','trail')
    await play(1)
    const speedOnly = await sample(.8)
    speed(speedOnly,1)
    assert(speedOnly.every(r=>r.right<0),'trail visible when off')
    await toggle('trail')
    await toggle('speed','speed')
    const trailOnly = await sample(.8)
    assert(trailOnly.some(r=>r.right>=0) && trailOnly.every(r=>r.speed==='—'),'speed and trail coupled')
    await toggle('speed')
    speed(await sample(.6),1)
    await open(blank)
    noBall(await sample(.3,true))
    await play(1)
    noBall(await sample(1.2))
    await pause()
    await page.setViewportSize({width:390,height:844})
    await page.waitForFunction(()=>document.documentElement.scrollWidth<=innerWidth+1 &&
      ['video','play','rate'].every(id=>{
        const rect=document.getElementById(id).getBoundingClientRect()
        return rect.width>0 && rect.left>=-1 && rect.right<=innerWidth+1
      }))
    assert.deepEqual(errors,[])
    console.log('PASS offline player, independent layers, pause, seek, replacement, blank frames, 390px')
  } finally { await browser.close() }
}

run().catch(e=>{console.error(e);process.exitCode=1})

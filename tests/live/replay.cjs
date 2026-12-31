// TEST-321. Native Edge playback, seeking, clicks and canvas. Only the arm
// positions for the two initial lifts are controlled. No accuracy claims.
'use strict'
const assert=require('node:assert/strict')
const path=require('node:path')
const {execFileSync}=require('node:child_process')
const {pathToFileURL}=require('node:url')
const {chromium}=require('playwright')
const ffmpeg=path.resolve(__dirname,'../../out/app/ddadca0cf491/core/media/ffmpeg.exe')

function blank() {
  const buffer=execFileSync(ffmpeg,['-v','error','-nostdin','-f','rawvideo','-pixel_format','gray',
    '-video_size','640x360','-framerate','30','-i','pipe:0','-an','-pix_fmt','yuv420p',
    '-c:v','libx264','-preset','ultrafast','-g','30','-bf','0',
    '-movflags','frag_keyframe+empty_moov','-f','mp4','pipe:1'],
  {input:Buffer.alloc(640*360*150,32),maxBuffer:4*1024*1024,windowsHide:true,timeout:20000})
  return {name:'TEST-321-blank.mp4',mimeType:'video/mp4',buffer}
}

function syntheticArms({name,size}) {
  // The test's sole input is an in-memory blank clip. Keep real worker timing
  // and leave both workers untouched during review, including all seek replies.
  const create=URL.createObjectURL.bind(URL)
  let fixture
  URL.createObjectURL=file=>{
    const src=create(file)
    if(file instanceof File && file.name===name && file.size===size && file.type==='video/mp4') fixture=src
    return src
  }
  window.Worker=class extends Worker {
    constructor(...args) {
      super(...args)
      this.addEventListener('message',({data})=>{
        const v=document.getElementById('video')
        if(!data.poses || !fixture || v.currentSrc!==fixture || v.videoWidth!==640 ||
          v.videoHeight!==360 || document.getElementById('events').childElementCount>=2) return
        const t=data.ms%2000
        const wrist=t<950?[75,0]:t<1250?[85,-30]:[55,-100]
        const pose=Array(33).fill(null)
        for(const [i,x,y] of [[11,-25,-50],[12,25,-50],[23,-25,50],[24,25,50],
          [14,75,-50],[16,...wrist]]) {
          pose[i]={x:(320+x)/640,y:(180+y)/360,visibility:.99,presence:.99}
        }
        data.poses=[pose]
      })
    }
  }
}

// Read the actual painted wrist, including the letterbox at phone width.
function sample() {
  const el=id=>document.getElementById(id), v=el('video'), c=el('overlay')
  const ctx=c.getContext('2d'), scale=Math.min(c.width/640,c.height/360)
  function gold(dx,dy) {
    const x=Math.round(c.width/2+dx*scale), y=Math.round(c.height/2+dy*scale)
    const data=ctx.getImageData(x-4,y-4,9,9).data
    for(let i=0;i<data.length;i+=4) {
      if(data[i]>240 && data[i+1]>205 && data[i+1]<245 && data[i+2]<155 && data[i+3]>190) return true
    }
    return false
  }
  return {t:v.currentTime,rate:v.playbackRate,paused:v.paused,seeking:v.seeking,
    badge:!el('badge').hidden,live:el('playerCount').textContent,
    hud:el('replayHud').hidden?'':el('replayHud').textContent,
    angle:el('metrics').querySelector('b').textContent,mid:gold(85,-30),high:gold(55,-100)}
}

async function run() {
  assert.equal(process.argv.length,3,'node tests/live/replay.cjs <standalone.html>')
  const url=pathToFileURL(path.resolve(process.argv[2])).href, clip=blank()
  const browser=await chromium.launch({channel:'msedge',headless:true,
    args:['--disable-background-networking','--disable-sync','--host-resolver-rules=MAP * ~NOTFOUND']})
  try {
    const ctx=await browser.newContext({serviceWorkers:'block',offline:true,viewport:{width:1366,height:900}})
    const errors=[]
    await ctx.route('**/*',route=>{
      const src=route.request().url()
      if(src===url || /^(blob|data):/.test(src)) return route.continue()
      errors.push('unexpected request '+new URL(src).protocol)
      return route.abort()
    })
    const page=await ctx.newPage()
    page.setDefaultTimeout(20000)
    page.on('pageerror',e=>errors.push(e.message))
    page.on('websocket',()=>errors.push('unexpected websocket'))
    await page.addInitScript(syntheticArms,{name:clip.name,size:clip.buffer.length})
    await page.goto(url)
    const $=id=>page.locator('#'+id)
    const rows=page.locator('#events > div')
    const locate=i=>rows.nth(i).getByRole('button',{name:/^定位/})
    const slow=i=>rows.nth(i).getByRole('button',{name:/^慢放/})
    await $('file').setInputFiles(clip)
    await page.waitForFunction(()=>document.getElementById('playerCount').textContent==='1',
      null,{timeout:60000})
    await $('overlay').click()
    await $('badge').waitFor({state:'visible'})
    await $('rate').selectOption('0.75')
    await $('play').click()
    await page.waitForFunction(()=>document.getElementById('events').childElementCount===2)
    await $('play').click()
    assert.ok(await $('video').evaluate(v=>v.paused))
    await $('rate').selectOption('1.5')
    for(const i of [0,1]) assert.match(await slow(i).textContent(),/举拍线索.*右手.*0\.5×/)
    const arrived=async i=>{
      await page.waitForFunction(i=>{
        const v=document.getElementById('video'), hud=document.getElementById('replayHud')
        return v.paused && !v.seeking && !hud.hidden && hud.textContent.startsWith('回看') &&
          document.getElementById('events').children[i].getAttribute('aria-current')==='true' &&
          document.getElementById('playerCount').textContent==='0'
      },i)
      const s=await page.evaluate(sample)
      assert.ok(!s.badge && s.high && !s.mid && s.angle==='68°','expected only the recorded wrist')
      assert.equal(s.rate,1.5)
      assert.equal(await $('rate').inputValue(),'1.5')
      assert.equal(await rows.count(),2)
      assert.match(await $('phase').textContent(),/^回看/)
      return s.t
    }
    const playing=()=>page.waitForFunction(()=>{
      const v=document.getElementById('video'), hud=document.getElementById('replayHud')
      return !v.paused && !v.seeking && v.playbackRate===.5 && !hud.hidden && hud.textContent.startsWith('慢放')
    })
    await locate(1).click()
    const cue=await arrived(1)
    assert.ok(cue>=1.25 && cue<1.6)
    await $('bones').uncheck()
    assert.equal((await page.evaluate(sample)).high,false)
    await $('bones').check()
    await arrived(1)
    await $('video').evaluate(v=>{
      window.landings=[]
      v.addEventListener('seeked',()=>window.landings.push(v.currentTime))
    })
    await slow(1).click()
    await playing()
    const seen=[]
    const start=Date.now()
    while(Date.now()-start<6000) {
      const s=await page.evaluate(sample)
      if(s.paused && s.hud.startsWith('回看')) break
      if(!s.seeking && !s.paused && s.hud.startsWith('慢放')) seen.push(s)
      await page.evaluate(()=>new Promise(requestAnimationFrame))
    }
    assert.ok(seen.length>5 && seen.every(s=>s.rate===.5 && !s.badge && s.live==='0'))
    assert.ok(seen.some(s=>s.mid && s.angle==='117°'),'missing recorded intermediate wrist')
    assert.ok(seen.some(s=>s.t>cue+.2 && s.angle==='—' && !s.mid && !s.high),'stale arm in follow-through')
    const duration=Number(seen[0].hud.match(/(\d+) 毫秒/)[1])/1000
    assert.ok(Math.abs(await arrived(1)-cue)<.002)
    const landings=await page.evaluate(()=>window.landings)
    assert.equal(landings.length,2)
    assert.ok(Math.abs(landings[0]-(cue-duration-.35))<.05 && Math.abs(landings[1]-cue)<.002)
    assert.ok(Math.abs(seen.at(-1).t-(cue+.45))<.12)
    console.log('PASS controlled lift, actual seeked events, recorded wrist pixels, 0.5x, return to cue')

    await page.setViewportSize({width:390,height:844})
    await slow(1).click()
    await locate(0).click()
    const other=await arrived(0)
    assert.ok(other>=3.25 && other<3.6,'last choice must replace pending playback')
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1 &&
      ['#replayHud','#rate','#play','#events button'].every(selector=>
        [...document.querySelectorAll(selector)].every(n=>{
          const r=n.getBoundingClientRect()
          return r.width>0 && r.left>=-1 && r.right<=innerWidth+1
        }))))
    await slow(0).press('Enter')
    await playing()
    await page.keyboard.press('Escape')
    await $('replayHud').waitFor({state:'hidden'})
    assert.ok(await $('video').evaluate(v=>v.paused && v.playbackRate===1.5))
    await slow(1).click()
    await playing()
    await $('rate').selectOption('0.75')
    await $('replayHud').waitFor({state:'hidden'})
    await page.waitForFunction(t=>document.getElementById('video').currentTime>t+.7,cue)
    await $('play').click()
    assert.ok(await $('video').evaluate(v=>v.paused && v.playbackRate===.75))
    assert.equal(await rows.count(),2)
    assert.equal(await $('badge').isHidden(),true)
    assert.deepEqual(errors,[])
    console.log('PASS 390px, keyboard, rapid switches, Escape, manual speed takes priority')
  } finally { await browser.close() }
}

run().catch(e=>{console.error(e);process.exitCode=1})

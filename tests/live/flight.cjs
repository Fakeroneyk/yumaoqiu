// TEST-329. Only the H.264 input is synthetic. Observe the single page's real
// shuttle worker, displayed speed and painted trajectory without supplying results.
'use strict'
const assert=require('node:assert/strict')
const path=require('node:path')
const {execFileSync}=require('node:child_process')
const {pathToFileURL}=require('node:url')
const {chromium}=require('playwright')
const ffmpeg=path.resolve(__dirname,'../../out/app/ddadca0cf491/core/media/ffmpeg.exe')

function x(n) {
  if(!n) return null
  if(n<=24) return n%2?40:60
  if(n<=46) return 280-20*Math.abs(n-35)
  return n<60?null:24+2*(n-60)
}
function clip() {
  const frames=Buffer.alloc(320*180*190,42)
  for(let n=1;n<190;n++) {
    const left=x(n)
    if(left===null) continue
    for(let y=50;y<55;y++) {
      const i=(n*180+y)*320+left
      frames.fill(235,i,i+5)
    }
  }
  const buffer=execFileSync(ffmpeg,['-v','error','-nostdin','-f','rawvideo','-pixel_format','gray',
    '-video_size','320x180','-framerate','25','-i','pipe:0','-an','-pix_fmt','yuv420p',
    '-c:v','libx264','-preset','ultrafast','-crf','8','-g','25','-bf','0',
    '-movflags','frag_keyframe+empty_moov','-f','mp4','pipe:1'],
  {input:frames,maxBuffer:4*1024*1024,windowsHide:true,timeout:20000})
  return {name:'TEST-329-flight.mp4',mimeType:'video/mp4',buffer}
}

function observe() {
  const rows=window.flightLog=[]
  const el=id=>document.getElementById(id)
  window.flightDisplay=()=>{
    const c=el('overlay'), k=Math.min(c.width/320,c.height/180)
    const y=Math.round(c.height/2+(52.5-90)*k)
    const pixels=c.getContext('2d').getImageData(0,y-4,c.width,9).data
    let lo=c.width,hi=-1
    for(let i=3;i<pixels.length;i+=4) if(pixels[i]>24) {
      const px=(i>>2)%c.width
      lo=Math.min(lo,px); hi=Math.max(hi,px)
    }
    return {span:hi<0?0:(hi-lo+1)/k,hud:!el('hud').hidden,
      value:el('speedValue').textContent,velocity:el('velocity').textContent}
  }
  // Register behind the page's onmessage handler, after its synchronous draw.
  const send=Worker.prototype.postMessage
  Worker.prototype.postMessage=function(d,...rest) {
    if(d.kind==='shuttle') this.addEventListener('message',({data})=>{
      if(data.ball) rows.push({n:data.ms/40,path:data.ball.trail.map(p=>p.t/40),
        cx:data.ball.point?.x*320,...window.flightDisplay()})
    })
    return send.call(this,d,...rest)
  }
}

function display(row,speed,line) {
  assert.equal(row.hud,speed!==null)
  assert.equal(row.value,speed===null?'—':String(speed))
  assert.equal(row.velocity,row.value)
  assert.ok(line?row.span>6:row.span===0,'unexpected painted span '+row.span)
}
function checkSequence(rows) {
  // Count only consecutive source frames. Skipped observations cannot prove
  // stability. The onset and first reversal are intentionally unconstrained.
  let run=0,last=-1,quiet=0
  for(const row of rows.filter(r=>r.n>=1 && r.n<=24)) {
    run=row.n===last+1?run+1:1
    last=row.n
    if(run>=6) {
      display(row,null,false)
      assert.ok(row.path.length<2)
      quiet++
    }
  }
  assert.ok(quiet>=6,'not enough consecutive alternating observations')
  const flight=rows.filter(r=>r.n>=29 && r.n<=45)
  assert.ok(flight.filter(r=>r.n<35).length>=4 && flight.filter(r=>r.n>35).length>=5)
  for(const row of flight) {
    assert.ok(row.path.every(n=>n>=25),'a rejected point reappeared in the new trail')
    assert.ok(Math.abs(row.cx-x(row.n)-2.5)<.6,'off-centre shuttle at '+row.n)
    display(row,500,true)
  }
  assert.ok(flight.some(r=>r.n>35 && r.path.includes(35) && r.path.some(n=>n<35)),
    'single reversal lost its incoming trajectory')
  console.log('PASS alternating points suppressed, confirmed frames',quiet,'return at 500 px/s')
}

async function run() {
  assert.equal(process.argv.length,3,'node tests/live/flight.cjs <standalone.html>')
  const url=pathToFileURL(path.resolve(process.argv[2])).href, input=clip()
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
    await page.addInitScript(observe)
    await page.goto(url)
    const $=id=>page.locator('#'+id)
    const read=()=>page.evaluate(()=>window.flightDisplay())
    const count=()=>page.evaluate(()=>window.flightLog.length)
    await $('analysis').uncheck()
    await $('bones').uncheck()
    await $('file').setInputFiles(input)
    await page.waitForFunction(()=>window.flightLog.length>0)
    await $('rate').selectOption('0.5')
    await $('play').click()
    await page.waitForFunction(()=>window.flightLog.at(-1).n>=49)
    await $('play').click()
    checkSequence(await page.evaluate(()=>window.flightLog))
    display(await read(),null,false)

    async function clearOnSeek(action) {
      const before=await count()
      await action()
      await page.waitForFunction(before=>{
        const video=document.getElementById('video')
        return video.paused && !video.seeking && window.flightLog.length>before &&
          Math.abs(window.flightLog.at(-1).n*.04-video.currentTime)<.055
      },before)
      display(await read(),null,false)
    }
    async function normal(rate) {
      await $('rate').selectOption(String(rate))
      const before=await count()
      await $('play').click()
      await page.waitForFunction(n=>window.flightLog.length>=n+12,before)
      await $('play').click()
      await page.waitForFunction(()=>document.getElementById('video').paused)
      display(await read(),50,true)
    }
    await clearOnSeek(()=>$('video').evaluate(v=>{v.currentTime=2.8}))
    await normal(1)
    await $('speed').uncheck()
    display(await read(),null,true)
    await $('speed').check()
    display(await read(),50,true)
    await $('trail').uncheck()
    display(await read(),50,false)
    await $('speed').uncheck()
    display(await read(),null,false)
    const before=await count()
    await $('trail').check()
    await $('speed').check()
    await page.waitForFunction(n=>window.flightLog.length>n,before)
    display(await read(),null,false)
    await normal(.5)
    await clearOnSeek(()=>$('forward').click())
    await normal(1)
    await clearOnSeek(()=>$('video').evaluate(v=>{v.currentTime=2.12}))
    assert.deepEqual(errors,[])
    console.log('PASS 50 px/s at 1x and 0.5x, independent layers, reset, step and seek')
  } finally { await browser.close() }
}
run().catch(e=>{console.error(e);process.exitCode=1})

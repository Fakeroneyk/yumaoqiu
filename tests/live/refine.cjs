// TEST-327. Native Edge transport and inference timing on a generated blank
// clip. Controlled joints exercise the UI, not the accuracy of the model.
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
  {input:Buffer.alloc(640*360*240,32),maxBuffer:4*1024*1024,windowsHide:true,timeout:20000})
  return {name:'TEST-327-blank.mp4',mimeType:'video/mp4',buffer}
}

function controlled({name,size}) {
  const create=URL.createObjectURL.bind(URL)
  let fixture
  URL.createObjectURL=file=>{
    const src=create(file)
    if(file instanceof File && file.name===name && file.size===size && file.type==='video/mp4') fixture=src
    return src
  }
  const probe=window.refineTest={mode:'arm',sent:[],received:[],pending:null}
  const stamp=d=>[d.ms,d.epoch,d.seq]
  function pose(dx,arm,knee=false) {
    // 48-pixel shoulder-to-hip projection. The lower body is usually hidden.
    const p=Array(33).fill(null)
    const joints=[[11,-12,-24],[12,12,-24],[23,-12,24],[24,12,24],[14,36,-24],[16,36,0]]
    if(knee) joints.push([26,12,54],[28,12,84])
    for(const [i,x,y] of joints) {
      p[i]={x:(320+dx+x)/640,y:(180+y)/360,visibility:(i===16 && !arm) ? .35 : .99,presence:.99}
    }
    return p
  }
  window.Worker=class extends Worker {
    postMessage(d,...args) {
      if(d.refine===true) probe.sent.push(stamp(d))
      super.postMessage(d,...args)
    }
    constructor(...args) {
      super(...args)
      this.addEventListener('message',event=>{
        const {data}=event, v=document.getElementById('video')
        if(!fixture || v.currentSrc!==fixture || v.videoWidth!==640 || v.videoHeight!==360) return
        const mode=probe.mode
        if(data.refine===true) {
          if('poses' in data) throw Error('a local refinement must not replace the entire frame')
          probe.received.push(stamp(data))
          data.zoom=[pose(mode==='wrong'?100:0,mode!=='hidden')]
          if(mode==='cancel' || mode==='resume') {
            // Hold this actual reply until the user has invalidated the choice.
            event.stopImmediatePropagation()
            probe.pending=()=>{probe.pending=null;this.onmessage(event)}
          }
        } else if(data.poses) {
          data.poses=[pose(0,mode==='ready',mode==='knee')]
          if(mode==='wrong') data.poses.push(pose(100,true))
          data.zoom=[]
        }
      })
    }
  }
}

async function run() {
  assert.equal(process.argv.length,3,'node tests/live/refine.cjs <standalone.html>')
  const url=pathToFileURL(path.resolve(process.argv[2])).href,clip=blank()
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
    await page.addInitScript(controlled,{name:clip.name,size:clip.buffer.length})
    await page.goto(url)
    const $=id=>page.locator('#'+id)
    const v=$('video'),overlay=$('overlay'),badge=$('badge')
    await $('file').setInputFiles(clip)
    await page.waitForFunction(()=>document.getElementById('playerCount').textContent==='1',
      null,{timeout:60000})
    const readings=()=>$('metrics').locator('b').allTextContents()
    const refined=()=>overlay.evaluate(c=>c.dataset.refined==='true')
    const empty=['—','—','—']
    let total=0
    async function pick(mode,t,retry=true) {
      if(t) {
        await v.evaluate((video,{mode,t})=>{
          window.refineTest.mode=mode
          video.currentTime=t
        },{mode,t})
        await page.waitForFunction(t=>{
          const video=document.getElementById('video')
          return video.paused && !video.seeking && document.getElementById('badge').hidden &&
            Math.abs(Number(document.getElementById('overlay').dataset.poseMs)-t*1000)<40 &&
            Number(document.getElementById('playerCount').textContent)>0
        },t)
      }
      await overlay.click()
      await badge.waitFor({state:'visible'})
      if(retry) {
        total++
        await page.waitForFunction(n=>window.refineTest.received.length>=n,total)
      }
      await checkRequests()
      assert.ok(await v.evaluate((video,t)=>video.paused && Math.abs(video.currentTime-t)<.04,t))
    }
    async function checkRequests() {
      const {sent,received}=await page.evaluate(async()=>{
        // Refinement starts on the next paint. Also catch a repeated request.
        for(let i=0;i<5;i++) await new Promise(requestAnimationFrame)
        const {sent,received}=window.refineTest
        return {sent,received}
      })
      assert.equal(sent.length,total,'expected one retry only for an empty observation')
      assert.deepEqual(received,sent)
      assert.equal(await page.locator('#events > div').count(),0)
      assert.equal(await $('lossHud').isHidden(),true)
    }
    await pick('arm',0)
    assert.ok(await refined())
    assert.match(await badge.textContent(),/局部/)
    assert.deepEqual(await readings(),['90°','—','—'])
    assert.equal(await $('playerCount').textContent(),'1')
    for(const [mode,t] of [['wrong',1],['hidden',2]]) {
      await pick(mode,t)
      assert.ok(await badge.isVisible())
      assert.ok(await $('release').isEnabled())
      assert.ok(!await refined())
      assert.deepEqual(await readings(),empty)
      assert.equal(await $('playerCount').textContent(),mode==='wrong'?'2':'1')
    }
    console.log('PASS one local arm, no legs invented, other player and still-hidden wrist rejected')
    await pick('ready',3,false)
    assert.deepEqual(await readings(),['90°','—','—'])
    assert.ok(!await refined())
    await pick('knee',4,false)
    assert.deepEqual(await readings(),['—','180°','—'])
    assert.ok(!await refined())
    console.log('PASS existing elbow or knee prevents any retry')

    await pick('cancel',5)
    assert.deepEqual(await readings(),empty)
    await $('release').click()
    await page.evaluate(()=>window.refineTest.pending())
    await checkRequests()
    assert.ok(await badge.isHidden())
    assert.ok(!await refined())
    assert.deepEqual(await readings(),empty)
    await pick('resume',6)
    await $('rate').selectOption('0.5')
    await $('play').click()
    await page.waitForFunction(()=>!document.getElementById('video').paused)
    await page.evaluate(()=>window.refineTest.pending())
    await page.waitForFunction(()=>document.getElementById('video').currentTime>6.4)
    await checkRequests()
    assert.ok(!await refined())
    assert.deepEqual(await readings(),empty)
    assert.ok(await v.evaluate(video=>!video.paused && video.playbackRate===.5))
    assert.deepEqual(errors,[])
    console.log('PASS cancellation and resumed playback reject late local readings')
  } finally { await browser.close() }
}

run().catch(e=>{console.error(e);process.exitCode=1})

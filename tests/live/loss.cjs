// TEST-325. Real Edge playback and worker timing, controlled poses on an
// in-memory blank clip. This exercises the player, not tracking accuracy.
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
  return {name:'TEST-325-blank.mp4',mimeType:'video/mp4',buffer}
}

function controlled({name,size,lossMs,offset}) {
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
        if(!data.poses || !fixture || v.currentSrc!==fixture ||
           v.videoWidth!==640 || v.videoHeight!==360) return
        // A disappears. B remains visible far outside A's recovery region
        // with a distinct elbow angle, so a paused user can immediately reselect.
        const other=data.ms>=lossMs
        const wrist=other?[55,-100]:[75,0]
        const pose=Array(33).fill(null)
        for(const [i,x,y] of [[11,-25,-50],[12,25,-50],[23,-25,50],[24,25,50],
          [14,75,-50],[16,...wrist]]) {
          pose[i]={x:(320+x+(other?offset:0))/640,y:(180+y)/360,visibility:.99,presence:.99}
        }
        data.poses=[pose]
        data.zoom=[]
      })
    }
  }
}

async function run() {
  assert.equal(process.argv.length,3,'node tests/live/loss.cjs <standalone.html>')
  const url=pathToFileURL(path.resolve(process.argv[2])).href, clip=blank()
  const lossMs=1500, offset=155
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
    await page.addInitScript(controlled,{name:clip.name,size:clip.buffer.length,lossMs,offset})
    await page.goto(url)
    const $=id=>page.locator('#'+id)
    const v=$('video'), overlay=$('overlay'), prompt=$('lossHud'), option=$('pauseOnLoss')
    await $('file').setInputFiles(clip)
    await page.waitForFunction(()=>document.getElementById('playerCount').textContent==='1',
      null,{timeout:60000})
    assert.equal(await option.isChecked(),false)
    await $('rate').selectOption('0.5')
    await v.evaluate(video=>{
      window.stops=[]
      video.addEventListener('pause',()=>window.stops.push(video.currentTime))
    })
    const state=()=>v.evaluate(video=>({t:video.currentTime,paused:video.paused,
      rate:video.playbackRate,stops:window.stops.length}))
    const noSelection=async()=>{
      assert.ok(await $('badge').isHidden())
      assert.ok(await $('release').isDisabled())
      assert.deepEqual(await $('metrics').locator('b').allTextContents(),['—','—','—'])
    }
    async function pick(dx,angle) {
      const r=await overlay.boundingBox(), k=Math.min(r.width/640,r.height/360)
      await overlay.click({position:{x:r.width/2+dx*k,y:r.height/2}})
      await $('badge').waitFor({state:'visible'})
      assert.equal(await $('metrics').locator('b').first().textContent(),angle)
      assert.ok(await prompt.isHidden())
      assert.ok((await state()).paused,'selection must not start playback')
    }
    async function play() {
      await $('play').click()
      await page.waitForFunction(()=>!document.getElementById('video').paused)
      assert.ok(await prompt.isHidden())
      assert.equal((await state()).rate,.5)
    }
    async function runningUntil(t,stops) {
      await page.waitForFunction(t=>{
        const video=document.getElementById('video')
        return video.currentTime>=t || video.paused
      },t)
      const s=await state()
      assert.ok(!s.paused && s.t>=t,'unexpected pause at '+s.t)
      assert.equal(s.stops,stops)
      assert.equal(s.rate,.5)
      assert.ok(await prompt.isHidden())
    }
    async function rewind() {
      await $('play').click()
      await page.waitForFunction(()=>document.getElementById('video').paused)
      await v.evaluate(video=>{video.currentTime=0})
      await page.waitForFunction(()=>{
        const video=document.getElementById('video')
        return !video.seeking && video.currentTime<.05 &&
          Number(document.getElementById('overlay').dataset.poseMs)<50 &&
          document.getElementById('playerCount').textContent==='1'
      })
      await noSelection()
      assert.ok(await prompt.isHidden())
    }

    await pick(0,'90°')
    await play()
    await runningUntil(2.5,0)
    await noSelection()
    console.log('PASS default off, selection lost without a pause')
    await rewind()
    await option.check()
    await pick(0,'90°')
    const before=(await state()).stops
    await play()
    await runningUntil(.2,before)
    await $('release').click()
    await runningUntil(2.5,before)
    await noSelection()
    console.log('PASS manual release cannot trigger loss pause')

    for(const reselect of [true,false]) {
      await rewind()
      assert.ok(await option.isChecked())
      await pick(0,'90°')
      const expected=(await state()).stops+1
      await play()
      await page.waitForFunction(n=>window.stops.length>=n,expected)
      const s=await state()
      assert.ok(s.paused && s.t>=lossMs/1000 && s.t<3,'expected a stop after the target disappeared')
      assert.equal(s.stops,expected)
      assert.equal(s.rate,.5)
      await prompt.waitFor({state:'visible'})
      assert.ok((await prompt.textContent()).trim().length)
      await noSelection()
      await page.waitForFunction(ms=>Number(document.getElementById('overlay').dataset.poseMs)>=ms &&
        document.getElementById('playerCount').textContent==='1',lossMs)
      assert.ok(await prompt.isVisible(),'late pose replies must not dismiss the prompt')
      if(reselect) await pick(offset,'68°')
      assert.ok(Math.abs((await state()).t-s.t)<.02)
      await play()
      await runningUntil(s.t+.8,expected)
      if(reselect) {
        assert.ok(await $('badge').isVisible())
        assert.equal(await $('metrics').locator('b').first().textContent(),'68°')
      } else await noSelection()
      assert.equal(await page.locator('#events > div').count(),0)
      console.log('PASS single loss pause, resume '+(reselect?'with B':'without selection'))
    }
    for(const id of ['bones','trail','speed','analysis','pauseOnLoss']) assert.ok(await $(id).isChecked())
    assert.deepEqual(errors,[])
  } finally { await browser.close() }
}

run().catch(e=>{console.error(e);process.exitCode=1})

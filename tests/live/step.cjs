// TEST-341. Real local MP4 files, Edge decoding and native controls. Verify
// against sequential decoding, not the frame index built by the page.
'use strict'
const assert=require('node:assert/strict')
const fs=require('node:fs')
const path=require('node:path')
const {spawnSync}=require('node:child_process')
const {pathToFileURL}=require('node:url')
const {chromium}=require('playwright')
const root=path.resolve(__dirname,'../..')
const ffmpeg=path.join(root,'out/app/ddadca0cf491/core/media/ffmpeg.exe')
const width=320,height=180,area=width*height

function media(args,input) {
  const env={...process.env}
  delete env.FFREPORT
  const child=spawnSync(ffmpeg,['-nostdin','-hide_banner','-nostats',...args],
    {input,env,windowsHide:true,timeout:30000,maxBuffer:6*1024*1024})
  assert.equal(child.status,0,'local FFmpeg failed '+(child.error?.code??''))
  return child
}

function encode(dir,name,id,count,rate) {
  const file=path.join(dir,name+'.mp4'),variable=id===0,audio=id===1
  const raw=Buffer.alloc(area*count,32)
  const ticks=[]
  for(let i=0;i<count;i++) {
    ticks.push((variable?4*i+i%2:i)*12000/rate)
    // A moving white stripe identifies the frame. A second identifies the file.
    for(const [y,x] of [[40,10+5*i],[110,20+30*id]]) for(let j=0;j<24;j++) {
      const pos=area*i+width*(y+j)+x
      raw.fill(224,pos,pos+4)
    }
  }
  media(['-v','error','-n','-f','rawvideo','-pixel_format','gray','-video_size','320x180',
    '-framerate',String(rate),'-i','pipe:0',
    ...(audio?['-f','lavfi','-i','anullsrc=r=48000:cl=mono:d=1',
      '-map','1:a:0','-map','0:v:0','-c:a','aac','-b:a','32k']:['-an']),
    ...(variable?['-vf','setpts=4*N+mod(N\\,2)']:[]),
    '-fps_mode:v','passthrough','-enc_time_base:v','1:'+rate,'-pix_fmt','yuv420p',
    '-c:v','libx264','-preset','veryfast','-crf','8','-g','25','-bf',variable?'3':'0',
    '-x264-params','b-adapt=0:scenecut=0','-video_track_timescale','12000',
    ...(audio?['-movflags','+faststart']:[]),file],raw)
  const {stdout,stderr}=media(['-v','info','-i',file,'-map','0:v:0','-an','-vf','settb=1/12000,showinfo',
    '-fps_mode:v','passthrough','-pix_fmt','gray','-f','rawvideo','pipe:1'])
  const log=stderr.toString('utf8')
  const frames=[...log.matchAll(/\bn:\s*(\d+)\s+pts:\s*(-?\d+)\s+pts_time:.*?\btype:\s*([IPB])/g)]
  assert.equal(frames.length,count)
  assert.equal(stdout.length,area*count)
  if(variable) assert(frames.some(m=>m[3]==='B'),'expected B frames')
  if(audio) assert.match(log,/Stream #0:0[^\r\n]*Audio:/)
  const us=frames.map((m,i)=>{
    assert.equal(+m[1],i)
    assert.equal(+m[2],ticks[i])
    for(const [y,x] of [[50,10+5*i],[120,20+30*id]]) {
      const p=i*area+width*y
      assert.equal(stdout.subarray(p,p+width).findIndex(n=>n>150),x)
    }
    return +m[2]*1e6/12000
  })
  return {file,id,count,us}
}

function picture() {
  const $=id=>document.getElementById(id),v=$('video'),s=$('frameStatus')
  const f=new VideoFrame(v),pts=f.timestamp
  f.close()
  const c=new OffscreenCanvas(320,180),ctx=c.getContext('2d',{willReadFrequently:true})
  ctx.drawImage(v,0,0)
  function stripe(y) {
    return ctx.getImageData(0,y,320,1).data.findIndex((n,i)=>i%4===0 && n>150)/4
  }
  return {pts,frame:(stripe(50)-10)/5,file:(stripe(120)-20)/30,paused:v.paused,seeking:v.seeking,
    index:s.dataset.index,state:s.dataset.state,label:s.textContent}
}

async function run() {
  assert.equal(process.argv.length,3,'node tests/live/step.cjs PAGE')
  const url=pathToFileURL(path.resolve(process.argv[2])).href
  const lab=path.join(root,'.local'),base=path.join(lab,'341-step')
  assert.equal(fs.realpathSync.native(lab),lab)
  fs.mkdirSync(base,{recursive:true})
  assert.equal(fs.realpathSync.native(base),base)
  const dir=fs.mkdtempSync(path.join(base,'run-'))
  console.log('TEST-341',path.basename(dir))
  const variable=encode(dir,'variable',0,60,120),fast=encode(dir,'audio-first',1,60,60)
  const single=encode(dir,'single',2,1,10)
  const browser=await chromium.launch({channel:'msedge',headless:true,
    args:['--disable-background-networking','--disable-sync','--host-resolver-rules=MAP * ~NOTFOUND']})
  try {
    const page=await browser.newPage({serviceWorkers:'block',offline:true,acceptDownloads:false,
      viewport:{width:1366,height:900}})
    const errors=[]
    await page.route('**/*',route=>{
      const u=route.request().url()
      if(u===url || /^(blob|data):/.test(u)) return route.continue()
      errors.push('unexpected request '+new URL(u).protocol)
      return route.abort()
    })
    page.on('pageerror',e=>errors.push(e.name))
    page.on('websocket',()=>errors.push('unexpected websocket'))
    await page.goto(url)
    const $=id=>page.locator('#'+id),prev=$('framePrev'),next=$('frameNext')
    const marks=page.locator('#events>div[data-manual]'),notes=page.locator('#noteList>div')
    let clip,checked=0
    function checkImage(p,i) {
      assert(p.paused && !p.seeking)
      assert.equal(p.file,clip.id)
      assert.equal(p.frame,i,JSON.stringify(p))
      assert(Math.abs(p.pts-clip.us[i])<1,JSON.stringify(p))
    }
    async function ready(i) {
      await page.waitForFunction(i=>{
        const $=id=>document.getElementById(id),v=$('video'),s=$('frameStatus')
        return v.paused && !v.seeking && v.readyState>=2 && s.dataset.state==='ready' &&
          s.dataset.index===String(i)
      },i,{timeout:8000}).catch(async()=>{
        const detail=await $('frameStatus').evaluate(s=>[s.dataset.state,s.dataset.index,s.textContent])
        throw Error('expected frame '+i+' '+JSON.stringify(detail))
      })
      const p=await page.evaluate(picture)
      checkImage(p,i)
      assert.equal(p.state,'ready')
      assert.equal(p.index,String(i))
      assert(p.label.match(/\d+/g)?.some(n=>Number(n)===i+1),p.label)
      assert(await prev.isVisible() && await next.isVisible())
      assert.equal(await prev.isDisabled(),i===0)
      assert.equal(await next.isDisabled(),i===clip.count-1)
      checked++
      return p
    }
    async function open(source) {
      clip=source
      await $('file').setInputFiles(source.file)
      await page.waitForFunction(name=>document.getElementById('name').textContent===name,path.basename(source.file))
      await ready(0)
    }
    await open(variable)
    await $('trail').uncheck()
    await $('side').selectOption('left')
    // An immediate user request while the first seek is pending must not
    // create a mark or a draft from the previous frame.
    await page.evaluate(()=>{
      const $=id=>document.getElementById(id)
      $('frameNext').click()
      if($('video').seeking || $('frameStatus').dataset.state==='pending') {
        $('markFrame').click()
        $('addNote').click()
      }
    })
    await ready(1)
    assert.equal(await marks.count(),0)
    assert(await $('noteEditor').isHidden())
    for(let i=2;i<variable.count;i++) {
      if(i===2) await next.click()
      else await next.press('Enter')
      const shown=await ready(i)
      if(i===9) {
        await $('markFrame').click()
        assert.equal(await marks.count(),1)
        assert.equal(await marks.first().evaluate(r=>r.current.samples[0].pts),shown.pts)
      }
    }
    for(let i=variable.count-2;i>=0;i--) {
      await prev.press('Enter')
      await ready(i)
    }
    assert(!await $('trail').isChecked() && await $('speed').isChecked() && await $('bones').isChecked())
    assert.equal(await $('side').inputValue(),'left')
    console.log('PASS 60 VFR frames including B, 118 adjacent steps, boundaries and settings')

    // This source time is 308.333 ms. A seek to the rounded display label
    // alone can land on the previous image. Check both navigation paths.
    await marks.first().locator('button').first().click()
    await page.waitForFunction(()=>{
      const $=id=>document.getElementById(id),v=$('video')
      return v.paused && !v.seeking && !$('replayHud').hidden && $('replayHud').textContent.startsWith('手动定格 · ') &&
        !$('replayHud').textContent.includes('未核对')
    })
    checkImage(await page.evaluate(picture),9)
    assert(await next.isHidden() || await next.isDisabled())
    await $('addNote').click()
    await $('noteText').fill('保留第十帧')
    const draft=await $('noteAt').textContent()
    assert.match(draft,/00:00\.308/)
    await $('saveNote').focus()
    await page.keyboard.press('Escape')
    await $('replayHud').waitFor({state:'hidden'})
    await ready(9)
    await prev.click()
    await ready(8)
    assert.equal(await $('noteAt').textContent(),draft)
    assert.equal(await $('noteText').inputValue(),'保留第十帧')
    await $('saveNote').click()
    assert.equal(await notes.locator('.locateNote').textContent(),'00:00.308')
    await notes.locator('.locateNote').click()
    await ready(9)
    assert.equal(await marks.count(),1)
    assert.equal(await notes.count(),1)
    console.log('PASS original marked image, draft, saved note and exact return')

    let confirmed=0
    const replace=d=>{confirmed++;return d.accept()}
    page.on('dialog',replace)
    await open(fast)
    page.off('dialog',replace)
    assert(confirmed>0)
    assert.equal(await marks.count()+await notes.count(),0)
    await page.setViewportSize({width:390,height:844})
    await $('forward').click()
    await ready(6)
    await $('back').click()
    await ready(0)
    await next.click()
    await ready(1)
    await prev.click()
    await ready(0)
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1 &&
      ['framePrev','frameNext','frameStatus','back','forward'].every(id=>{
        const r=document.getElementById(id).getBoundingClientRect()
        return r.width>0 && r.left>=-1 && r.right<=innerWidth+1
      })))
    await $('rate').selectOption('0.5')
    await $('play').click()
    await page.waitForFunction(()=>!document.getElementById('video').paused &&
      document.getElementById('video').currentTime>.1)
    assert(await next.isHidden() || await next.isDisabled())
    await $('play').click()
    await page.waitForFunction(()=>document.getElementById('frameStatus').dataset.state==='ready')
    const stopped=await page.evaluate(picture)
    await ready(stopped.frame)
    await open(single)
    await prev.evaluate(button=>button.click())
    await next.evaluate(button=>button.click())
    await ready(0)
    assert.deepEqual(errors,[])
    console.log('PASS audio-first 60fps, ±0.1 s, 390px, playback, file change and single frame',checked,'checks')
  } finally {await browser.close()}
}
run().catch(e=>{
  console.error('TEST-341 failed',e.name,e.stack?.match(/step\.cjs:(\d+)/)?.[1],e.message?.split('\n')[0])
  process.exitCode=1
})

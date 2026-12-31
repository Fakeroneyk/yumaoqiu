// TEST-333. A local 30 fps clip carries its own frame number and joint marks.
// Swap only the two detected poses, never the timestamps, events or player state.
'use strict'
const assert=require('node:assert/strict')
const path=require('node:path')
const {execFileSync}=require('node:child_process')
const {pathToFileURL}=require('node:url')
const {chromium}=require('playwright')
const people=require('./correct.cjs')
const ffmpeg=path.resolve(__dirname,'../../out/app/ddadca0cf491/core/media/ffmpeg.exe')

function movie() {
  const raw=Buffer.alloc(640*360*90,32)
  for(let i=0;i<90;i++) {
    function mark(x,y) {
      for(let row=y-6;row<y+6;row++) {
        const pos=(360*i+row)*640+x
        raw.fill(224,pos-6,pos+6)
      }
    }
    for(let b=0;b<7;b++) if(i&(1<<b)) mark(20+18*b,20)
    const [a,b]=people(Math.round(i*1000/30))
    for(const p of [a[16],b[28]]) mark(Math.round(p.x*640),Math.round(p.y*360))
  }
  const buffer=execFileSync(ffmpeg,['-v','error','-nostdin','-f','rawvideo','-pixel_format','gray',
    '-video_size','640x360','-framerate','30','-i','pipe:0','-an','-pix_fmt','yuv420p',
    '-c:v','libx264','-preset','ultrafast','-g','30','-bf','0',
    '-movflags','frag_keyframe+empty_moov','-f','mp4','pipe:1'],
  {input:raw,maxBuffer:4*1024*1024,windowsHide:true,timeout:20000})
  return {name:'TEST-333-marked.mp4',mimeType:'video/mp4',buffer}
}

function control({name,size},posesAt) {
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
        data.poses=posesAt(data.ms)
        data.zoom=[]
      })
    }
  }
}

// Inspect the visible video and the overlay independently, including letterboxing.
function inspect() {
  const $=id=>document.getElementById(id),v=$('video'),c=$('overlay')
  const f=new VideoFrame(v),ms=f.timestamp/1000
  f.close()
  const canvas=document.createElement('canvas')
  canvas.width=640
  canvas.height=360
  const src=canvas.getContext('2d',{willReadFrequently:true})
  src.drawImage(v,0,0)
  const white=(x,y)=>src.getImageData(x,y,1,1).data[0]>140
  let frame=0
  for(let b=0;b<7;b++) if(white(20+18*b,20)) frame+=1<<b
  const scale=Math.min(c.width/640,c.height/360)
  function gold(x,y) {
    const cx=Math.round(c.width/2+(x-320)*scale),cy=Math.round(c.height/2+(y-180)*scale)
    const data=c.getContext('2d').getImageData(cx-4,cy-4,9,9).data
    for(let i=0;i<data.length;i+=4) {
      if(data[i]>240 && data[i+1]>205 && data[i+1]<245 && data[i+2]<155 && data[i+3]>190) return true
    }
    return false
  }
  const points=[[245,150],[229,70],[475,290],[529,290]]
  const column=key=>['Elbow','Knee','Spread'].map(s=>$(key+s).textContent.trim())
  return {ms,frame,marks:points.map(p=>white(...p)),bones:points.map(p=>gold(...p)),
    metrics:[...$('metrics').querySelectorAll('b')].map(n=>n.textContent),start:column('start'),end:column('end'),
    live:!$('badge').hidden,pressed:['compareStart','compareEnd'].map(id=>$(id).getAttribute('aria-pressed'))}
}

async function run() {
  assert.equal(process.argv.length,3,'node tests/live/compare.cjs <standalone.html>')
  const url=pathToFileURL(path.resolve(process.argv[2])).href,clip=movie()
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
    page.on('pageerror',e=>errors.push(e.message))
    page.on('websocket',()=>errors.push('unexpected websocket'))
    const spec=JSON.stringify({name:clip.name,size:clip.buffer.length})
    await page.addInitScript({content:'('+control+')('+spec+','+people+')'})
    await page.goto(url)
    const $=id=>page.locator('#'+id),rows=page.locator('#events>div')
    const start=$('compareStart'),end=$('compareEnd')
    const expected=[{x:185,title:'举拍线索',start:['90°','—','—'],end:['68°','—','—']},
      {x:455,title:'跨步线索',start:['—','180°','40 像素'],end:['—','133°','94 像素']}]
    await $('file').setInputFiles(clip)
    await $('rate').selectOption('0.5')
    for(const [i,a] of expected.entries()) {
      if(i) await $('video').evaluate(v=>{v.currentTime=0})
      await page.waitForFunction(()=>{
        const $=id=>document.getElementById(id),v=$('video')
        return v.paused && !v.seeking && v.currentTime===0 && +$('overlay').dataset.poseMs===0 &&
          $('playerCount').textContent==='2'
      },null,{timeout:60000})
      await $('overlay').scrollIntoViewIfNeeded()
      const r=await $('overlay').boundingBox(),s=Math.min(r.width/640,r.height/360)
      await page.mouse.click(r.x+r.width/2+(a.x-320)*s,r.y+r.height/2-30*s)
      await $('badge').waitFor({state:'visible'})
      await $('play').click()
      await page.waitForFunction(n=>document.getElementById('events').childElementCount===n,i+1)
      await $('play').click()
      assert(await $('compare').isHidden())
      assert((await rows.first().textContent()).includes(a.title))
      Object.assign(a,await rows.first().evaluate(row=>({from:row.current.from,t:row.current.t})))
    }
    const [arm,leg]=expected
    assert(arm.from<960 && arm.t>=1360 && leg.from<1060 && leg.t>=1220)
    const labels=await rows.allTextContents()
    const locate=a=>rows.filter({hasText:a.title}).getByRole('button',{name:/^定位/}).click()
    const time=t=>'00:0'+(t/1000).toFixed(3)
    async function verify(a,atStart,draw=true) {
      const id=atStart?'compareStart':'compareEnd',t=atStart?a.from:a.t
      await page.waitForFunction(id=>{
        const $=id=>document.getElementById(id),v=$('video')
        return v.paused && !v.seeking && !$('compare').hidden && $(id).getAttribute('aria-pressed')==='true'
      },id,{timeout:8000}).catch(async()=>{
        throw Error('unconfirmed '+id+' '+await $('compareStatus').textContent())
      })
      const state=await page.evaluate(inspect)
      assert(Math.abs(state.ms-t)<.51,JSON.stringify({t,state}))
      assert.equal(state.frame,Math.round(t*30/1000),'decoded frame number')
      const joint=(a===arm?0:2)+(atStart?0:1)
      assert(state.marks[joint] && !state.marks[joint^1],'decoded joint marker')
      assert.deepEqual(state.bones,[0,1,2,3].map(i=>draw && i===joint),'recorded gold joints')
      assert.deepEqual(state.pressed,atStart?['true','false']:['false','true'])
      assert.deepEqual(state.start,a.start)
      assert.deepEqual(state.end,a.end)
      assert.deepEqual(state.metrics,atStart?a.start:a.end)
      assert(!state.live)
      const first=await start.textContent(),last=await end.textContent()
      assert(first.includes('起点') && first.includes(time(a.from)))
      assert(last.includes('提示时刻') && last.includes(time(a.t)))
    }
    await locate(arm)
    await verify(arm,false)
    assert.equal(await page.locator('#deck #compare').count(),1)
    await start.click()
    await verify(arm,true)
    await $('bones').uncheck()
    await verify(arm,true,false)
    await $('bones').check()
    await verify(arm,true)
    await $('addNote').click()
    await $('noteText').fill('保留举拍原时段')
    const draft=await $('noteAt').textContent()
    assert(draft.includes(time(arm.t)) && draft.includes(arm.title))
    await end.press('Enter')
    await verify(arm,false)
    await locate(leg)
    await verify(leg,false)
    assert.equal(await $('noteAt').textContent(),draft)
    assert.equal(await $('noteText').inputValue(),'保留举拍原时段')
    await $('saveNote').click()
    const note=page.locator('#noteList>div')
    assert.equal(await note.locator('.locateNote').textContent(),time(arm.t))
    assert((await note.textContent()).includes(arm.title))
    console.log('PASS overlapping actions, decoded PTS and marks, recorded joints, missing values, notes')

    await page.setViewportSize({width:390,height:844})
    await start.press('Enter')
    await verify(leg,true)
    assert(await page.evaluate(()=>{
      const picture=document.getElementById('stage').getBoundingClientRect()
      const values=document.getElementById('compare').getBoundingClientRect()
      return picture.top>=-1 && values.bottom<=innerHeight+1
    }),'BUG-502 show both the frame and endpoint readings after keyboard navigation')
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1 &&
      ['compare','compareStart','compareEnd','startSpread','endSpread'].every(id=>{
        const r=document.getElementById(id).getBoundingClientRect()
        return r.width>0 && r.left>=-1 && r.right<=innerWidth+1
      })))
    await end.press('Enter')
    await start.press('Enter')
    await end.press('Enter')
    await verify(leg,false)
    await page.keyboard.press('Escape')
    await $('compare').waitFor({state:'hidden'})
    assert(await $('replayHud').isHidden())
    await locate(arm)
    await verify(arm,false)
    await $('play').click()
    await page.waitForFunction(()=>!document.getElementById('video').paused && document.getElementById('compare').hidden)
    await $('play').click()
    assert.deepEqual(await rows.allTextContents(),labels)
    await note.locator('.locateNote').click()
    await page.waitForFunction(t=>{
      const v=document.getElementById('video')
      return v.paused && !v.seeking && Math.abs(v.currentTime*1000-t)<2
    },arm.t)
    assert(await $('compare').isHidden())
    assert.deepEqual(errors,[])
    console.log('PASS 390px, keyboard switching, Escape, playback and independent note location')
  } finally {await browser.close()}
}
if(require.main===module) run().catch(e=>{console.error(e);process.exitCode=1})
else module.exports={movie,control,inspect}

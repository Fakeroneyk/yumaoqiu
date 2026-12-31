// TEST-339. Real Edge video frames, local synthetic fixture and controlled
// detections only. Record, remove, compare and take notes through the UI.
'use strict'
const assert=require('node:assert/strict')
const path=require('node:path')
const {pathToFileURL}=require('node:url')
const {chromium}=require('playwright')
const {movie,control,inspect}=require('./compare.cjs')
const people=require('./correct.cjs')
const time=t=>'00:0'+(t/1000).toFixed(3)

function pixels(canvas) {
  const ctx=canvas.getContext('2d',{willReadFrequently:true})
  let frame=0
  for(let i=0;i<7;i++) if(ctx.getImageData(20+18*i,20,1,1).data[0]>140) frame|=1<<i
  function gold(x,y) {
    const p=ctx.getImageData(x-4,y-4,9,9).data
    for(let i=0;i<p.length;i+=4) {
      if(p[i]>240 && p[i+1]>205 && p[i+1]<245 && p[i+2]<155 && p[i+3]>190) return true
    }
    return false
  }
  return {frame,bones:[[245,150],[229,70],[475,290],[529,290]].map(p=>gold(...p))}
}

async function run() {
  assert.equal(process.argv.length,3,'node tests/live/mark.cjs <standalone.html>')
  const url=pathToFileURL(path.resolve(process.argv[2])).href,clip=movie()
  const browser=await chromium.launch({channel:'msedge',headless:true,
    args:['--disable-background-networking','--disable-sync','--host-resolver-rules=MAP * ~NOTFOUND']})
  try {
    const ctx=await browser.newContext({serviceWorkers:'block',offline:true,acceptDownloads:true,
      viewport:{width:1366,height:900}})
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
    const manual=page.locator('#events>div[data-manual]'),notes=page.locator('#noteList>div')
    async function pick(x) {
      await $('overlay').scrollIntoViewIfNeeded()
      const r=await $('overlay').boundingBox(),s=Math.min(r.width/640,r.height/360)
      await page.mouse.click(r.x+r.width/2+(x-320)*s,r.y+r.height/2-30*s)
      await $('badge').waitFor()
    }
    async function seek(t,needPlayers) {
      await $('video').evaluate((v,t)=>{v.currentTime=t},t)
      await page.waitForFunction(({t,needPlayers})=>{
        const $=id=>document.getElementById(id),v=$('video')
        if(v.seeking || !v.paused || Math.abs(v.currentTime-t)>.001 || !$('badge').hidden) return false
        const f=new VideoFrame(v)
        try {return Math.abs(f.timestamp/1e6-t)<.034 && (!needPlayers ||
          ($('playerCount').textContent==='2' && Math.abs(+$('overlay').dataset.poseMs-1000*t)<2))}
        finally {f.close()}
      },{t,needPlayers})
    }
    async function mark(angle) {
      const count=await manual.count(),state=await page.evaluate(inspect)
      await $('markFrame').click()
      assert.equal(await manual.count(),count+1,await $('markStatus').textContent())
      assert(await $('video').evaluate(v=>v.paused))
      assert(await $('replayHud').isHidden())
      assert.equal(await notes.count(),0)
      const row=rows.first()
      assert(await row.evaluate(r=>r.hasAttribute('data-manual')))
      const data=await row.evaluate(r=>{
        const {manual,title,t,side,samples}=r.current,s=samples[0]
        return {manual,title,t,side,count:samples.length,pts:s.pts,w:s.width,h:s.height,
          metrics:(s.metrics||[]).map(m=>m.value)}
      })
      assert(data.manual && data.title==='手动定格' && data.count===1)
      assert.equal(data.side,angle?'right':null)
      assert.deepEqual([data.w,data.h],[640,360])
      assert.equal(data.pts,Math.round(state.ms*1000))
      assert.equal(data.t,Math.round(state.ms))
      if(angle) assert(data.metrics.includes(angle),JSON.stringify(data))
      else assert.deepEqual(data.metrics,[])
      return {pts:data.pts,t:data.t,frame:state.frame,angle}
    }
    await $('file').setInputFiles(clip)
    await page.waitForFunction(()=>document.getElementById('playerCount').textContent==='2',null,{timeout:60000})
    await pick(185)
    await $('rate').selectOption('0.5')
    await $('play').click()
    await rows.first().waitFor()
    await $('play').click()
    assert.equal(await rows.count(),1)
    const auto=await rows.first().evaluate(r=>{
      const {title,t,samples}=r.current,pts=samples.at(-1).pts
      return {title,t,pts,frame:Math.round(pts*30/1e6),angle:'68°',joint:1}
    })
    assert.equal(auto.title,'举拍线索')
    await seek(.8,true)
    await pick(185)
    const arm=await mark('90°')
    arm.joint=0
    if(await $('markFrame').isVisible() && await $('markFrame').isEnabled()) await $('markFrame').click()
    assert.equal(await manual.count(),1,'same person and same frame duplicated')
    await pick(455)
    const foot=await mark('180°')
    assert.equal(foot.pts,arm.pts)
    await manual.first().locator('button').nth(1).click()
    assert.equal(await manual.count(),1)
    assert.deepEqual(await manual.first().evaluate(r=>r.current.samples[0].metrics.map(m=>m.value)),['90°'])
    await seek(.417,false)
    const raw=await mark(null)
    assert(Math.abs(raw.t-417)>5,'playhead must lie inside the marked frame')
    const records=[raw,arm,auto]
    const bones=record=>[0,1,2,3].map(i=>record.joint===i)
    async function locate(i) {
      const record=records[i]
      // A decoder can advance before the queued seeked callback. Keep
      // the actual frame and delay only delivery of this notification.
      if(i===1) await page.evaluate(()=>{
        const v=document.getElementById('video'),done=v.onseeked
        v.onseeked=()=>{
          v.onseeked=done
          window.finishLocate=()=>done.call(v)
        }
      })
      await rows.nth(i).locator('button').first().click()
      if(i===1) {
        await page.waitForFunction(()=>!!window.finishLocate)
        const pending=await page.evaluate(inspect)
        assert.match(await $('replayHud').textContent(),/正在定位/)
        assert(await $('pairOpen').isHidden())
        assert(!pending.bones.some(Boolean))
        assert(pending.metrics.every(value=>value==='—'))
        await page.evaluate(()=>{window.finishLocate();delete window.finishLocate})
      }
      await page.waitForFunction(({i,pts})=>{
        const $=id=>document.getElementById(id),v=$('video')
        if(!v.paused || v.seeking || $('replayHud').hidden || $('pairOpen').hidden ||
          $('events').children[i].getAttribute('aria-current')!=='true') return false
        const f=new VideoFrame(v)
        try {return f.timestamp===pts} finally {f.close()}
      },{i,pts:record.pts})
      const state=await page.evaluate(inspect)
      assert.equal(state.frame,record.frame)
      assert.deepEqual(state.bones,bones(record))
      if(record.angle) assert(state.metrics.includes(record.angle))
      else assert(!state.metrics.some(s=>/\d/.test(s)))
      if(record!==auto) {
        for(const id of ['compare','correct','fixUndo']) assert(await $(id).isHidden())
        assert.match(await $('replayHud').textContent(),/手动定格/)
      } else assert(await $('compare').isVisible())
      assert.equal(await notes.count(),0)
    }
    async function pair(i,j) {
      await $('pairOpen').click()
      await page.locator('#pairChoices button[data-row="'+(j+1)+'"]').click()
      await $('pairView').waitFor({timeout:10000})
      for(const [key,record] of [['A',records[i]],['B',records[j]]]) {
        const canvas=$('pair'+key),info=await $('pair'+key+'Info').textContent()
        assert.equal(await canvas.getAttribute('data-pts'),String(record.pts))
        assert.deepEqual(await canvas.evaluate(pixels),{frame:record.frame,bones:bones(record)})
        assert(info.includes(time(record.t)))
        if(record.angle) assert(info.includes(record.angle))
        else assert.doesNotMatch(info,/左手|右手|°|像素/)
      }
      assert(await $('pairPrev').isDisabled() && await $('pairNext').isDisabled())
      assert.doesNotMatch(await $('pairDifference').textContent(),/比\s*A|都显示为/)
      assert(await $('pair').evaluate(d=>d.scrollWidth<=d.clientWidth+1))
      await $('pairClose').click()
      await $('pair').waitFor({state:'hidden'})
      assert.equal((await page.evaluate(inspect)).frame,records[i].frame)
    }
    await locate(0)
    await $('addNote').click()
    await $('noteText').fill('保留原定格时刻')
    const draft=await $('noteAt').textContent()
    assert(draft.includes(time(raw.t)) && draft.includes('手动标记'),draft)
    await pair(0,1)
    await locate(1)
    await pair(1,2)
    await page.setViewportSize({width:390,height:844})
    await locate(2)
    await pair(2,1)
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1))
    assert.equal(await notes.count(),0)
    console.log('PASS manual, bare frame, same-frame players, source PTS, gold pixels, both pair directions')
    await manual.first().locator('button').nth(1).click()
    assert.equal(await manual.count(),1)
    assert.equal(await $('noteAt').textContent(),draft)
    assert.equal(await $('noteText').inputValue(),'保留原定格时刻')
    await $('saveNote').click()
    assert.equal(await notes.locator('.locateNote').textContent(),time(raw.t))
    assert((await notes.textContent()).includes('保留原定格时刻'))
    const [download]=await Promise.all([page.waitForEvent('download'),$('saveNotes').click()])
    const chunks=[]
    for await(const chunk of await download.createReadStream()) chunks.push(chunk)
    const buffer=Buffer.concat(chunks)
    const [note]=JSON.parse(buffer.toString('utf8')).notes
    assert.equal(note.action,null)
    assert.equal(note.from,raw.t)
    assert.equal(note.t,raw.t)
    const next={...clip,name:'TEST-339-other.mp4'}
    let confirmations=0,allow=false
    page.on('dialog',dialog=>{
      if(dialog.type()!=='confirm') errors.push(dialog.type())
      confirmations++
      return allow?dialog.accept():dialog.dismiss()
    })
    await $('file').setInputFiles(next)
    assert(confirmations>0)
    assert.equal(await rows.count(),2)
    assert.equal(await notes.count(),1)
    allow=true
    await $('file').setInputFiles(next)
    await page.waitForFunction(name=>document.getElementById('name').textContent===name &&
      document.getElementById('video').readyState>=2,next.name)
    assert.equal(await rows.count(),0)
    assert.equal(await notes.count(),0)
    for(const id of ['replayHud','pair','pairOpen']) assert(await $(id).isHidden())
    await $('loadNotes').setInputFiles({name:'memory.json',mimeType:'application/json',buffer})
    await notes.first().waitFor()
    assert.equal(await notes.locator('.locateNote').textContent(),time(raw.t))
    await notes.locator('.locateNote').click()
    await page.waitForFunction(t=>{
      const v=document.getElementById('video')
      return !v.seeking && Math.abs(v.currentTime*1000-t)<1
    },raw.t)
    assert.equal((await page.evaluate(inspect)).frame,raw.frame)
    assert.equal(await rows.count(),0)
    assert.deepEqual(errors,[])
    console.log('PASS 390px, removal, unchanged draft, source-time note JSON export/import, refuse and accept file change')
  } finally {await browser.close()}
}
run().catch(e=>{console.error(e);process.exitCode=1})

// TEST-307. Opening suggestions are optional and specific to one live scan.
'use strict'
const {chromium} = require('playwright')
const assert = require('node:assert/strict')
const path = require('node:path')
const fs = require('node:fs')
const {pathToFileURL} = require('node:url')
const root = path.resolve(__dirname,'../..')
const lab = path.join(root,'.local/307-opening')
fs.mkdirSync(lab,{recursive:true})
const dir = fs.mkdtempSync(path.join(lab,'test-'))
const target = process.argv[2] ? path.join(dir,'standalone.html') : path.join(root,'羽迹简版.html')
if (process.argv[2]) fs.copyFileSync(path.resolve(process.argv[2]),target,fs.constants.COPYFILE_EXCL)
const sample=require('./full_fixture.cjs').sample
const clip=path.join(dir,'opening.mp4')
console.log(path.basename(dir),path.basename(target))
async function run() {
  const browser = await chromium.launch({channel:'msedge',headless:true,
    args:['--disable-background-networking','--disable-sync','--host-resolver-rules=MAP * ~NOTFOUND']})
  try {
    const p = await browser.newPage({offline:true,acceptDownloads:true,serviceWorkers:'block',
      viewport:{width:1366,height:900}})
    const errors = []
    p.on('pageerror',e=>errors.push(e.message))
    p.on('request',r=>{if(!/^(file|blob|data):/.test(r.url())) errors.push('external')})
    p.setDefaultTimeout(22000)
    const $ = id=>p.locator('#'+id)
    const click = id=>$(id).click()
    const has = async (id,re)=>assert.match(await $(id).textContent(),re)
    const score = async (a,b)=>assert.deepEqual(await Promise.all(['home','away'].map(id=>$(id).textContent())),[String(a),String(b)])
    const open = async (saved,file=clip)=>{
      await p.goto(pathToFileURL(target).href)
      if (saved) {
        await $('bookFile').setInputFiles(saved)
        await p.waitForFunction(()=>!document.querySelector('#restore').disabled)
      }
      await $('videoFile').setInputFiles(file)
      await $('fullScan').waitFor({state:'visible'})
      await p.waitForFunction(()=>!document.querySelector('#fullScan').disabled)
    }
    const seek = async t=>{
      await p.locator('video').evaluate((v,t)=>{v.pause();v.currentTime=t},t)
      await p.waitForFunction(()=>!document.querySelector('video').seeking && document.querySelector('video').readyState>=2)
    }
    const save = async (id,name)=>{
      const ev=p.waitForEvent('download')
      await click(id)
      const dest=path.join(dir,name)
      await (await ev).saveAs(dest)
      if (id==='save' && await $('confirmSave').isVisible()) await click('confirmSave')
      return dest
    }
    const step = async text=>{
      await p.waitForFunction(s=>{
        const v=document.querySelector('video')
        return !document.querySelector('#reviewBox').hidden && document.querySelector('#reviewTitle').textContent.endsWith(s)
          && !document.querySelector('#mark').disabled && !v.seeking && v.readyState>=2
      },text)
      await p.locator('video').evaluate(v=>v.pause())
    }
    const ops=file=>JSON.parse(fs.readFileSync(file,'utf8')).book.ops
    const full=async()=>click('fullScan')
    // A short scan can finish while Playwright waits for the button to stop
    // moving. Activate the visible, enabled cancellation control on its first frame.
    const cancelScan=()=>p.waitForFunction(()=>{
      const b=document.getElementById('fullScan')
      if (!b.checkVisibility({visibilityProperty:true}) || b.matches(':disabled') ||
          !b.textContent.startsWith('取消查找')) return false
      b.click()
      return true
    })
    const body=f=>JSON.parse(fs.readFileSync(f,'utf8')).book
    let trial=0
    const hidden=async()=>assert(await $('openingHint').isHidden())
    const ask=async()=>{
      await $('openingHint').waitFor({state:'visible'})
      await has('openingHint',/01:13\.1/)
      await has('fullScan',/00:04\.6/)
      await score(0,0)
      assert(await $('undo').isDisabled())
    }
    const start=async(kind='opening')=>{
      const file=path.join(dir,kind+'.mp4')
      if(!fs.existsSync(file)) fs.writeFileSync(file,sample(kind),{flag:'wx'})
      await open(null,file)
      await hidden()
      await full()
      const count={opening:4,brief:4,training:3,isolated:5}[kind]
      await step('1 / '+count)
      await click('A')
      if(kind==='brief'){
        await step('2 / 4')
        assert(!await $('endGame').count())
        await click('exitReview');await seek(4.6);await click('moreScan');await click('limitGame')
      } else {
        await p.waitForFunction(()=>document.getElementById('endGame') && !document.getElementById('repeatHint').inert)
        await click('endGame')
      }
      await score(1,0);await hidden()
      const before=await save('save',kind+(++trial)+'.json')
      await click('nextGame')
      await score(0,0)
      return before
    }
    const first=await start()
    await ask()
    const empty=await save('save','empty.json')
    assert.equal(ops(empty).length,0)
    await click('previewOpening')
    await p.waitForFunction(()=>{
      const v=document.querySelector('video')
      return !v.seeking && !v.paused && v.currentTime>=73.1 && v.currentTime<76.6
    })
    await ask()
    await p.waitForFunction(()=>{
      const v=document.querySelector('video')
      return !v.seeking && v.paused && Math.abs(v.currentTime-76.6)<.002
    })
    await has('state',/本机复盘/)
    const replayed=await save('save','replayed.json')
    assert.equal(fs.readFileSync(empty,'utf8'),fs.readFileSync(replayed,'utf8'))
    const accept=await $('acceptOpening').elementHandle()
    await accept.evaluate(b=>{b.click();b.onclick()})
    await hidden();await score(0,0)
    await has('fullScan',/01:13\.1/)
    await click('undo');await has('fullScan',/00:04\.6/)
    await accept.evaluate(b=>b.onclick())
    assert(await $('redo').isEnabled())
    await click('redo')
    await has('fullScan',/01:13\.1/)
    const accepted=await save('save','accepted.json')
    assert.deepEqual(ops(accepted).map(o=>o.action),[{type:'begin',start:73100},{type:'undo'},{type:'redo'}])
    assert.equal(body(accepted).base.previousEnd,4600)
    await open(accepted,clip);await hidden()
    await has('fullScan',/01:13\.1/)
    await full();await step('1 / 3');await has('reviewAgain',/01:13\.1.*01:16\.6/)
    await click('B');await step('2 / 3');await click('exitReview')
    const scored=await save('save','scored.json')
    await score(0,1)
    assert.deepEqual(body(scored).scanRanges,body(first).scanRanges.slice(1))
    assert.equal(ops(scored).at(-1).action.entry.start,73100)
    await open(first,clip);await score(1,0);await click('nextGame')
    await hidden();await score(0,0);await has('fullScan',/00:04\.6/)
    console.log('PASS preview no edit, accept once, undo and redo, reopen then 0:1, stored times alone give no hint')
    // An existing file without scan times gains them on the next scan.
    await open(accepted,clip)
    await full();await step('1 / 3');await click('exitReview')
    await has('state',/查找结果未保存/)
    p.once('dialog',d=>d.accept())
    await click('reset')
    assert.equal(await p.locator('video').count(),0)
    console.log('PASS previously empty scan protected, deliberate discard works')
    await start('opening');await ask()
    const stale=await $('acceptOpening').elementHandle()
    await full();await cancelScan();await has('status',/查找已取消，手录不变/)
    await stale.evaluate(b=>b.onclick())
    await hidden();await score(0,0);await has('fullScan',/00:04\.6/)
    assert(await $('undo').isDisabled())
    await start('opening');await ask()
    const old=await $('acceptOpening').elementHandle()
    await click('moreScan');await click('selectCourt')
    await old.evaluate(b=>b.onclick());await hidden()
    const rect=await $('boardCanvas').boundingBox()
    const w=Math.min(rect.width,rect.height*16/9)
    const point=f=>p.mouse.move(rect.x+rect.width/2+w*f,rect.y+rect.height/2+w*9/16*f)
    await point(-.35);await p.mouse.down();await point(.35);await p.mouse.up()
    await click('applyCourt');await old.evaluate(b=>b.onclick())
    assert(await $('clearCourt').isVisible());await hidden();await score(0,0)
    assert(await $('undo').isDisabled())
    console.log('PASS stale after scan cancellation and court change')
    for(const kind of ['brief','training','isolated']){
      await start(kind);await hidden();await has('fullScan',/00:04\.6/)
      await score(0,0)
      assert(await $('undo').isDisabled())
    }
    console.log('PASS no opening hint after short rest, only two activities, or isolated then group')
    await start('opening');await ask()
    const prior=await $('acceptOpening').elementHandle()
    await click('moreScan');await click('scan')
    await p.waitForFunction(()=>document.querySelector('#clips .clip') && !document.getElementById('scan').textContent.includes('取消'))
    await prior.evaluate(b=>b.onclick())
    await hidden();await score(0,0);await has('fullScan',/00:04\.6/)
    assert(await $('undo').isDisabled())
    console.log('PASS quick search invalidates earlier opening controls')
    assert.deepEqual(errors,[])
  } finally {await browser.close()}
}
run().catch(e=>{console.error(e);process.exitCode=1})

// TEST-285. Offline playback, synthetic inputs and real saved drafts.
'use strict'
const {chromium} = require('playwright')
const assert = require('node:assert/strict')
const path = require('node:path')
const fs = require('node:fs')
const {pathToFileURL} = require('node:url')
const root = path.resolve(__dirname,'../..')
const lab = path.join(root,'.local/285-end')
fs.mkdirSync(lab,{recursive:true})
const dir = fs.mkdtempSync(path.join(lab,'test-'))
const target = process.argv[2] ? path.join(dir,'standalone.html') : path.join(root,'羽迹简版.html')
if (process.argv[2]) fs.copyFileSync(path.resolve(process.argv[2]),target,fs.constants.COPYFILE_EXCL)
const clip = path.join(dir,'finish.mp4')
fs.writeFileSync(clip,require('./full_fixture.cjs').sample('finish'),{flag:'wx'})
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
    p.setDefaultTimeout(12000)
    const $ = id=>p.locator('#'+id)
    const click = id=>$(id).click()
    const has = async (id,re)=>assert.match(await $(id).textContent(),re)
    const score = async (a,b)=>assert.deepEqual(await Promise.all(['home','away'].map(id=>$(id).textContent())),[String(a),String(b)])
    const rows = async (...choices)=>assert.deepEqual(
      await p.locator('.game select:not(.server)').evaluateAll(items=>items.map(el=>el.value).reverse()),choices)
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
    const stopped=async()=>{
      await p.waitForFunction(()=>document.querySelector('#reviewBox').hidden &&
        !document.querySelector('#fullScan').disabled && document.querySelector('#fullResult').textContent.includes('局末'))
    }
    const report=async name=>fs.readFileSync(await save('export',name+'.txt'),'utf8')
    const long=path.join(dir,'long.mp4')
    fs.writeFileSync(long,require('./full_fixture.cjs').sample('multi'),{flag:'wx'})
    await open();await full()
    for(let i=1;i<=21;i++) {
      await step(i+' / 23');await click('A')
    }
    await stopped();await score(21,0)
    await has('fullResult',/本次已核对 21 条.*局末后 2 段/)
    const closed=await save('save','closed.json')
    assert.equal(ops(closed).length,21)
    assert.match(await report('closed'),/本局共 21 条记录.*\r?\n.*局末/)
    await seek(220)
    for(const key of ['A','B','let','pending']) {
      await click(key);await has('status',/局末/);await score(21,0)
    }
    await click('undo');await score(20,0)
    await click('redo');await score(21,0)
    await open(closed);await full();await stopped()
    await has('fullResult',/没有新的/)
    assert.equal(ops(await save('save','again.json')).length,21)
    await click('moreScan');await click('scan')
    await p.waitForFunction(()=>!document.querySelector('#clips').hidden)
    assert.equal(await p.locator('#clips .clip').count(),12)
    assert(!(await $('clips').textContent()).includes('03:37'))
    await p.locator('.game select:not(.server)').first().selectOption('pending')
    await score(20,0)
    await full();await step('1 / 3')
    await click('A');await stopped();await score(21,0)
    console.log('PASS final point, no auto-play, manual guards, undo, redo, rescan, early correction')

    const title=JSON.parse(fs.readFileSync(closed,'utf8')).book.base.title
    const seeded=async (values,extra=[])=>({
      name:'old.json',mimeType:'application/json',
      buffer:Buffer.from(await p.evaluate(async ({values,title,extra})=>{
        const b=RallyBook
        let d=b.create({title,mode:'unknown',initial:[0,0],target:21,game:null})
        const add=(choice,start,end)=>{
          d=b.apply(d,d.ops.length,{type:'add',entry:{choice,start,end,note:'原备注'}})
        }
        for(let i=0;i<values.length;i++) add(values[i],i*15,i*15+10)
        for (const row of extra) add(...row)
        return b.pack(d)
      },{values,title,extra}))
    })
    await open(await seeded('AB'.repeat(20)))
    await full();await step('1 / 23');await click('A');await step('2 / 23')
    await score(21,20);await click('A');await stopped();await score(22,20)
    await open(await seeded('AB'.repeat(29)))
    await full();await step('1 / 23');await click('B');await stopped();await score(29,30)
    const pending=await seeded('A'.repeat(20),[['pending',1100,4600],['A',7100,10600],['pending',13300,16000]])
    await open(pending);await full();await step('1 / 1')
    await has('reviewAgain',/00:01\.1/)
    await click('A');await has('status',/局末/)
    await click('mark');await stopped()
    await score(21,0);await has('issue',/1 球待确认/)
    await click('issue');await has('status',/局末/)
    assert(await $('reviewBox').isHidden())
    await p.locator('.game select:not(.server)').first().selectOption('B')
    await score(21,0)
    assert.equal(await p.locator('.game select:not(.server)').first().inputValue(),'pending')
    assert.match(await report('pending'),/待确认.*21∶0.*原备注/)
    await open(await seeded('A'.repeat(22)));await score(22,0)
    await has('insight',/局末/)
    await p.locator('.game select:not(.server)').first().selectOption('replay')
    await score(21,0);await click('undo');await score(22,0)
    console.log('PASS deuce and cap, missing early rally, existing pending after end and old conflicts')
    const pause=async text=>{
      await p.waitForFunction(s=>{
        const el=id=>document.getElementById(id), v=document.querySelector('video')
        return el('reviewTitle').textContent.endsWith(s) && el('endGame') && !el('repeatHint').inert &&
          el('A').disabled && el('B').disabled && el('mark').disabled && el('let').disabled &&
          el('pending').disabled && !v.seeking && v.readyState>=2
      },text)
      assert(await $('sameGame').isVisible())
      assert(await $('selectBoard').isHidden() && await $('splitRally').isHidden())
    }
    await open(null,long);await full();await step('1 / 4');await click('A')
    await pause('2 / 4')
    const stale=await $('sameGame').elementHandle()
    await p.setViewportSize({width:320,height:740})
    assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
    await $('A').evaluate(e=>e.onclick())
    await $('pending').evaluate(e=>e.onclick())
    await rows('A')
    await $('endGame').evaluate(e=>{e.click();e.onclick()})
    await stopped();await stale.evaluate(e=>e.onclick());await rows('A');await score(1,0)
    await has('insight',/手动局末 00:04\.6/)
    const saved=await save('save','manual.json')
    assert.deepEqual(ops(saved).map(o=>o.action.type),['add','finish'])
    assert.equal(ops(saved).at(-1).action.end,4600)
    await click('undo');assert(await $('clearEnd').isHidden())
    await click('redo');assert(await $('clearEnd').isVisible())
    await open(saved,long)
    await full();await stopped()
    await has('fullResult',/没有新的/)
    await seek(150);await click('A');await has('status',/局末/)
    assert.match(await report('manual'),/手动局末 00:04\.6/)
    const remove=await $('clearEnd').elementHandle()
    await remove.click()
    await click('undo');await remove.evaluate(e=>e.onclick())
    assert(await $('clearEnd').isVisible())
    await click('redo')
    await full();await pause('1 / 3')
    const prior=await $('endGame').elementHandle()
    await $('sameGame').evaluate(e=>{e.click();e.onclick()})
    await step('1 / 3');await prior.evaluate(e=>e.onclick())
    await click('B');await step('2 / 3')
    await click('exitReview');await score(1,1)
    await p.setViewportSize({width:1366,height:900})
    console.log('PASS manual end, save, rescan, release, resume, stale and duplicate actions, narrow')

    // A 60 second gap asks. A 59.999 second gap does not.
    const exact=async end=>{
      const data=await p.evaluate(async ({raw,end})=>{
        const config=JSON.parse(raw).book.base,b=RallyBook
        return b.pack(b.apply(b.create(config),0,{type:'add',entry:{start:1000,end,choice:'A',note:'旧判'}}))
      },{raw:fs.readFileSync(saved,'utf8'),end})
      return {name:'test.json',mimeType:'application/json',buffer:Buffer.from(data)}
    }
    await open(await exact(53100),long);await full();await pause('1 / 3')
    await click('exitReview');assert(await $('clearEnd').isHidden())
    await open(await exact(53101),long);await full();await step('1 / 3')
    await click('exitReview');await rows('A')
    console.log('PASS long break at threshold and below, exit leaves cutoff unset')
    await open(null,long);await full();await step('1 / 4');await click('A')
    await pause('2 / 4');await click('sameGame');await step('2 / 4')
    await click('pending');await step('3 / 4');await click('A')
    await pause('4 / 4');await click('exitReview')
    await score(2,0);await rows('A','A')
    await has('metrics',/最多连得1 分/)
    await has('insight',/2 段未核.*01:53/)
    const text=await report('missed')
    assert.match(text,/未核片段　0:01:53.100 – 0:02:06.600/)
    assert.match(text,/未核片段　0:04:01.100 – 0:04:04.600/)
    const partial=await save('save','missed.json')
    assert.equal(ops(partial).length,2)
    const ranges=[[1100,4600],[113100,126600],[137100,140600],[241100,244600]]
    assert.deepEqual(JSON.parse(fs.readFileSync(partial,'utf8')).book.scanRanges,ranges)
    await open(partial,long)
    await has('metrics',/最多连得1 分/)
    await has('insight',/2 段未核/)
    await full();await step('1 / 2')
    await click('A');await pause('2 / 2');await click('exitReview')
    await score(3,0);await has('metrics',/最多连得3 分/)
    await has('insight',/1 段未核/)
    await click('undo');await has('metrics',/最多连得1 分/);await has('insight',/2 段未核/)
    await click('redo');await has('metrics',/最多连得3 分/)
    // Even after a rescan that offers just the last interval, undoing the
    // middle decision must restore the original gap after a restart.
    for (const name of ['repair','rescanned']) {
      if (name==='rescanned') {
        await full();await pause('1 / 1');await click('exitReview')
      }
      const repaired=await save('save',name+'.json')
      assert.deepEqual(JSON.parse(fs.readFileSync(repaired,'utf8')).book.scanRanges,ranges)
      await open(repaired,long);await score(3,0);await has('metrics',/最多连得3 分/)
      await click('undo');await score(2,0);await has('metrics',/最多连得1 分/)
      await has('insight',/2 段未核.*01:53/)
      const details = s=>s.slice(s.indexOf('未核片段'))
      assert.equal(details(await report(name)),details(text))
      await click('redo');await has('metrics',/最多连得3 分/)
    }
    console.log('PASS restart and undo with and without a rescan restore the same report')
    await open(closed);await has('metrics',/最多连得21 分/)
    assert(!(await $('insight').textContent()).includes('段未核'))
    console.log('PASS skipped and unreviewed gaps break streaks, times survive restart, repair, undo, redo and reset')
    assert.deepEqual(errors,[])
  } finally {await browser.close()}
}
run().catch(e=>{console.error(e);process.exitCode=1})

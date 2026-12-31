// TEST-303. Two sequences of 21 rallies, separated by a long interval.
'use strict'
const {chromium} = require('playwright')
const assert = require('node:assert/strict')
const path = require('node:path')
const fs = require('node:fs')
const {pathToFileURL} = require('node:url')
const root = path.resolve(__dirname,'../..')
const lab = path.join(root,'.local/303-break')
fs.mkdirSync(lab,{recursive:true})
const dir = fs.mkdtempSync(path.join(lab,'test-'))
const target = process.argv[2] ? path.join(dir,'standalone.html') : path.join(root,'羽迹简版.html')
if (process.argv[2]) fs.copyFileSync(path.resolve(process.argv[2]),target,fs.constants.COPYFILE_EXCL)
const clip = path.join(dir,'two.mp4')
fs.writeFileSync(clip,require('./full_fixture.cjs').sample('twoGames'),{flag:'wx'})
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
    const report=async name=>fs.readFileSync(await save('export',name+'.txt'),'utf8')
    const long=path.join(dir,'long.mp4')
    fs.writeFileSync(long,require('./full_fixture.cjs').sample('multi'),{flag:'wx'})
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
    const body=f=>JSON.parse(fs.readFileSync(f,'utf8')).book
    const closed=()=>p.waitForFunction(()=>document.querySelector('#reviewBox').hidden &&
      !document.querySelector('#fullScan').disabled)
    const gapTimes=async pattern=>{
      await has('gapRows',pattern)
      assert(!/03:37|04:01/.test(await $('gapRows').textContent()))
    }
    await open();await full()
    for(let i=1;i<=21;i++) {
      await step(i+' / 42');await click(i===21?'pending':'A')
    }
    await pause('22 / 42')
    await has('endGame',/02:04\.6/)
    await score(20,0)
    const stale=await $('sameGame').elementHandle()
    await $('endGame').evaluate(b=>{b.click();b.onclick()})
    await closed()
    await stale.evaluate(b=>b.onclick())
    await score(20,0)
    await gapTimes(/02:01\.1.*02:04\.6/)
    await has('insight',/1 段未核.*本局终点 02:04\.6/)
    const before=await save('save','before.json')
    const history=ops(before)
    assert.equal(history.length,21)
    assert.deepEqual(history.at(-1).action,{type:'limit',end:124600})
    assert.equal(body(before).scanRanges.length,42)
    const one=await report('before')
    assert.match(one,/未核片段　0:02:01\.100 – 0:02:04\.600/)
    assert(!one.includes('0:03:37'))
    await click('undo');await has('insight',/22 段未核/)
    await click('redo');await has('insight',/1 段未核/)
    await open(before);await score(20,0)
    await gapTimes(/02:01\.1.*02:04\.6/)
    await full();await step('1 / 1');await has('reviewAgain',/02:01\.1.*02:04\.6/)
    await click('A');await closed()
    await score(21,0)
    const done=await save('save','complete.json')
    assert.deepEqual(ops(done).slice(0,-1),history)
    assert.equal(body(done).scanRanges.length,21)
    const text=await report('complete')
    assert.match(text,/我方 21 ∶ 0 对方/)
    assert.match(text,/本局共 21 条记录，计分 21 条/)
    assert(!text.includes('未核片段'))
    await open(done);await full()
    await p.waitForFunction(()=>document.querySelector('#fullResult').textContent.includes('没有新的'))
    await score(21,0)
    await click('undo');await score(20,0);await gapTimes(/02:01.*02:04/)
    await click('redo');await score(21,0)
    console.log('PASS two games, 20-0 before the break, only skipped 21st remains, 21-0 after reload, no second game')

    await open(null,long);await full();await step('1 / 4');await click('A')
    await pause('2 / 4');await click('sameGame');await step('2 / 4')
    await click('pending');await step('3 / 4');await click('pending')
    await pause('4 / 4');await has('endGame',/02:20\.6/)
    await click('endGame');await closed()
    await score(1,0)
    await gapTimes(/01:53\.1.*02:06\.6.*02:17\.1.*02:20\.6/)
    const two=await save('save','twoSkipped.json')
    assert.deepEqual(ops(two).map(o=>o.action.type),['add','limit'])
    assert.equal(ops(two).at(-1).action.end,140600)
    await open(two,long);await score(1,0)
    await gapTimes(/01:53\.1.*02:17\.1/)
    await full();await step('1 / 2');await click('B');await step('2 / 2')
    await click('A');await closed();await score(2,1)
    await rows('A','B','A')
    console.log('PASS two skipped before a later break, visible without rescanning, both recoverable')
    // No score yet. Only a deliberate boundary choice creates a revision.
    await open(null,long);await full();await step('1 / 4');await click('pending')
    await pause('2 / 4');await has('endGame',/00:04\.6/)
    await p.setViewportSize({width:320,height:750})
    assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
    const ignored=await $('endGame').elementHandle()
    await $('A').evaluate(b=>b.onclick())
    await $('pending').evaluate(b=>b.onclick())
    await click('sameGame');await step('2 / 4')
    await ignored.evaluate(b=>b.onclick())
    await click('pending');await step('3 / 4')
    await click('pending');await pause('4 / 4')
    await has('endGame',/02:20\.6/)
    await click('exitReview')
    await rows();await score(0,0)
    assert(await $('undo').isDisabled())
    assert.equal(ops(await save('save','ignored.json')).length,0)
    await p.setViewportSize({width:1366,height:900})
    await full();await step('1 / 4')
    await click('pending');await pause('2 / 4')
    await click('endGame');await closed()
    await rows();await score(0,0);await gapTimes(/00:01\.1.*00:04\.6/)
    const empty=await save('save','zero.json')
    assert.deepEqual(ops(empty).map(o=>o.action),[{type:'limit',end:4600}])
    await open(empty,long)
    await has('insight',/1 段未核.*本局终点 00:04\.6/)
    await full();await step('1 / 1');await click('B');await closed()
    await score(0,1);await rows('B')
    await click('undo');await click('undo')
    await score(0,0);await has('fullScan',/^整段找球并核分$/)
    await full();await step('1 / 4');await click('mark')
    await step('2 / 4');await click('exitReview')
    await rows('replay')
    console.log('PASS unscored, continue, stale, exit, set first boundary, undo, new game excluded, replay alone not a game')

    // A later record precludes an earlier end, even with skipped clips.
    await open(null,long)
    await seek(138);await click('mark');await seek(140);await click('B')
    await full();await step('1 / 3');await click('pending')
    await step('2 / 3');await click('pending')
    await pause('3 / 3');await has('endGame',/02:20$/)
    await click('endGame');await closed()
    await has('insight',/2 段未核.*手动局末 02:20/)
    const protectedBook=await save('save','later.json')
    assert.deepEqual(ops(protectedBook).at(-1).action,{type:'finish',end:140000})
    await open(protectedBook,long);await score(0,1)
    await has('gapRows',/00:01\.1.*01:53\.1/)
    console.log('PASS later old mark protected with original manual end and two earlier gaps')
    // An ordinary skipped rally is still evidence of play after a
    // skipped replay. The break begins after the replay, not before it.
    const replay=path.join(dir,'with-replay.mp4')
    fs.writeFileSync(replay,require('./replay_fixture.cjs').sample('interval'),{flag:'wx'})
    await open(null,replay);await full()
    await step('1 / 3');await click('pending')
    await p.waitForFunction(()=>document.querySelector('#originalClip') &&
      !document.querySelector('#pending').disabled && !document.querySelector('video').seeking)
    await has('reviewTitle',/2 \/ 3/)
    await click('pending')
    await p.waitForFunction(()=>document.querySelector('#reviewTitle').textContent.includes('3 / 3') &&
      !document.querySelector('#repeatHint').inert)
    console.log('after skipped replay',await $('repeatHint').innerText())
    assert(await $('endGame').isVisible())
    await pause('3 / 3')
    await has('endGame',/00:14\.6/)
    await click('endGame');await closed()
    const throughReplay=await save('save','replay.json')
    assert.deepEqual(ops(throughReplay).map(o=>o.action),[{type:'limit',end:14600}])
    await open(throughReplay,replay)
    await rows();await score(0,0)
    await gapTimes(/00:01\.6.*00:06\.6.*00:09\.6.*00:14\.6/)
    console.log('PASS ordinary skip then suspected repeat, break still offered, no score')
    assert.deepEqual(errors,[])
  } finally {await browser.close()}
}
run().catch(e=>{console.error(e);process.exitCode=1})

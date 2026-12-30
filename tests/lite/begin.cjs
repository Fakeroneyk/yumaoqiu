// TEST-287. Keep original video times when a recording includes an earlier game.
'use strict'
const {chromium} = require('playwright')
const assert = require('node:assert/strict')
const path = require('node:path')
const fs = require('node:fs')
const {pathToFileURL} = require('node:url')
const root = path.resolve(__dirname,'../..')
const lab = path.join(root,'.local/287-begin')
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
    const more=async()=>{if(await $('searchTools').isHidden()) await click('moreScan')}
    const begin=async t=>{await more();await seek(t);await click('startGame')}
    const body=file=>JSON.parse(fs.readFileSync(file,'utf8')).book
    const ready=async()=>p.waitForFunction(()=>{
      const v=document.querySelector('video')
      return v && !v.seeking && v.readyState>=2 && !document.querySelector('#A').disabled
    })
    await open()
    await has('fullScan',/^整段找球并核分$/)
    assert(await $('startGame').isHidden())
    await begin(228);await has('status',/片头/);assert(await $('undo').isDisabled())
    await begin(216.25)
    await has('fullScan',/03:36\.25/);await has('insight',/本局起点 03:36\.25/)
    await click('undo');await has('fullScan',/^整段找球并核分$/)
    await click('redo');await has('fullScan',/03:36\.25/)
    const only=await save('save','start.json')
    assert.deepEqual(ops(only).map(o=>o.action),[{type:'begin',start:216250},{type:'undo'},{type:'redo'}])
    await open(only);await ready()
    assert.equal(await p.locator('video').evaluate(v=>v.currentTime),216.25)
    await full();await step('1 / 2');await has('reviewAgain',/03:37/)
    await click('A');await step('2 / 2');await click('exitReview')
    await score(1,0);await has('insight',/1 段未核/)
    const one=await save('save','one.json')
    assert(body(one).scanRanges.every(([start])=>start>=216250))
    assert.equal(body(one).scanRanges.length,2)
    await open(one);await ready();await full();await step('1 / 1')
    await click('B');await score(1,1)
    const result=await report('both')
    assert.match(result,/本局起点 03:36\.25/);assert.match(result,/本局共 2 条记录/)
    assert(!result.includes('未核片段'))
    await begin(222);await has('status',/已有记录/)
    await p.locator('.adjust').last().click()
    await seek(210);await click('setStart');await click('applyTime')
    await has('status',/早于本局起点/);await click('cancelTime')
    await score(1,1)
    assert.equal(ops(await save('save','both.json')).length,5)
    console.log('PASS seek before game, save start alone, resume 2 then 1, report and earlier edit refused')

    await open(only);await ready();await more()
    await click('scan')
    await p.waitForFunction(()=>document.querySelectorAll('.clip .accept').length===2)
    const late=await p.locator('.clip .accept').first().elementHandle()
    await click('clearStart');await late.evaluate(el=>el.onclick())
    assert(await $('clips').isHidden());assert(await $('issue').isHidden())
    await click('undo');await has('insight',/本局起点/)
    await seek(30);await click('mark');await has('status',/早于本局起点/)
    await click('A');await has('status',/本局起点/);await score(0,0)
    await seek(218);await click('B');await score(0,1)
    assert.equal(ops(await save('save','manual.json')).at(-1).action.entry.start,216250)
    console.log('PASS quick scan limited, stale suggestion rejected, manual 8 s fallback clipped')

    await open(null,long)
    await full();await step('1 / 4');await click('exitReview')
    await has('insight',/4 段未核/);await begin(114.25)
    await has('insight',/3 段未核.*01:54\.25/)
    await click('undo');await has('insight',/4 段未核/)
    await begin(110);await full();await step('1 / 3');await click('A')
    await step('2 / 3');await click('B')
    await $('endGame').waitFor({state:'visible'});await click('endGame')
    await score(1,1)
    const bounded=await save('save','bounds.json')
    await open(bounded,long);await ready();await has('insight',/本局起点 01:50.*手动局末/)
    await full()
    await p.waitForFunction(()=>document.querySelector('#fullResult').textContent.includes('没有新的'))
    await score(1,1)
    assert.match(await report('bounded'),/本局起点 01:50.*手动局末/)
    await click('clearEnd');await full()
    await $('sameGame').waitFor({state:'visible'});await click('sameGame');await step('1 / 1')
    await click('exitReview')
    await p.setViewportSize({width:320,height:740});await more()
    assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
    await click('clearStart');await full();await step('1 / 2');await has('reviewAgain',/00:01\.1/)
    await score(1,1)
    console.log('PASS gaps clipped and restored, both boundaries, clear, prior records retained, narrow and offline')
    assert.deepEqual(errors,[])
  } finally {await browser.close()}
}
run().catch(e=>{console.error(e);process.exitCode=1})

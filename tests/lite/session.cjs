// TEST-301. Warm-up, 23 rallies and two practice drills without a long break.
'use strict'
const {chromium} = require('playwright')
require('../../components/rl_lite/ledger.js')
const assert = require('node:assert/strict')
const path = require('node:path')
const fs = require('node:fs')
const {pathToFileURL} = require('node:url')
const root = path.resolve(__dirname,'../..')
const lab = path.join(root,'.local/301-game')
fs.mkdirSync(lab,{recursive:true})
const dir = fs.mkdtempSync(path.join(lab,'test-'))
const target = process.argv[2] ? path.join(dir,'standalone.html') : path.join(root,'羽迹简版.html')
if (process.argv[2]) fs.copyFileSync(path.resolve(process.argv[2]),target,fs.constants.COPYFILE_EXCL)
const clip = path.join(dir,'session.mp4')
fs.writeFileSync(clip,require('./full_fixture.cjs').sample('session'),{flag:'wx'})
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
    p.setDefaultTimeout(24000)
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
    const more=async()=>{if(await $('searchTools').isHidden()) await click('moreScan')}
    const begin=async t=>{await more();await seek(t);await click('startGame')}
    const body=file=>JSON.parse(fs.readFileSync(file,'utf8')).book
    const ready=async()=>p.waitForFunction(()=>{
      const v=document.querySelector('video')
      return v && !v.seeking && v.readyState>=2 && !document.querySelector('#A').disabled
    })
    const limit=async t=>{await more();await seek(t);await click('limitGame')}
    const ranges=Array.from({length:23},(_,i)=>[7100+i*6000,10600+i*6000])
    const choices=()=>p.locator('.game select:not(.server)').evaluateAll(ss=>ss.map(s=>s.value).reverse())
    const endScan=()=>p.waitForFunction(()=>document.querySelector('#fullResult').textContent.includes('没有新的'))
    const whole=[...('ABBA'+'A'.repeat(19))]
    await open();await ready()
    assert(await $('limitGame').isHidden())
    await limit(0);await has('status',/晚于本局起点/);assert(await $('undo').isDisabled())
    await limit(143.75)
    await has('insight',/本局终点 02:23\.75/)
    const endOnly=await save('save','limit.json')
    assert.deepEqual(ops(endOnly).map(o=>o.action),[{type:'limit',end:143750}])
    await open(endOnly);await ready();await has('fullScan',/到 02:23\.75/)
    await begin(144);await has('status',/早于本局终点/)
    await begin(6.25);await has('fullScan',/00:06\.25.*02:23\.75/)
    await limit(6.25);await has('status',/晚于本局起点/)
    await limit(150);await has('insight',/终点 02:30/)
    await click('undo');await has('insight',/终点 02:23\.75/)
    await click('redo');await has('insight',/终点 02:30/)
    await click('undo');await has('insight',/终点 02:23\.75/)
    await p.setViewportSize({width:320,height:740})
    assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
    const scoped=await save('save','bounds.json')
    await p.setViewportSize({width:1366,height:900})
    await open(scoped);await ready()
    assert.equal(await p.locator('video').evaluate(v=>v.currentTime),6.25)
    await full()
    for (let i=0;i<23;i++) {
      await step((i+1)+' / 23')
      if (i===0) assert(await $('limitGame').isHidden())
      await click(i===4?'pending':whole[i])
    }
    await score(20,2)
    assert.deepEqual(await choices(),whole.filter((_,i)=>i!==4))
    await has('fullResult',/02:23\.75.*已核对 22 条.*跳过 1 条/)
    await has('insight',/1 段未核/)
    const mid=await save('save','mid.json')
    assert.deepEqual(body(mid).scanRanges,ranges)
    console.log('PASS warm-up, 23 in range across two windows, skip fifth, 20-2 and two practice drills excluded')
    await open(mid);await ready();await score(20,2)
    await limit(141);await has('status',/已有记录/)
    await seek(145);await click('A');await has('status',/本局终点/)
    await click('mark');await has('status',/本局终点/)
    await p.locator('.adjust').first().click()
    await seek(149);await click('setEnd');await click('applyTime')
    await has('status',/终点/);await click('cancelTime')
    await score(20,2)
    assert.deepEqual(body(await save('save','protected.json')),body(mid))
    await full();await step('1 / 1');await has('reviewAgain',/00:31\.1.*00:34\.6/)
    await click('A');await score(21,2)
    assert.deepEqual(await choices(),whole)
    const finished=await save('save','end.json')
    const result=await report('finished')
    assert.match(result,/我方 21 ∶ 2 对方/)
    assert.match(result,/得胜球结束 02:22\.6/)
    assert.match(result,/本局共 23 条记录，计分 23 条/)
    assert.match(result,/本局起点 00:06\.25.*本局终点 02:23\.75/)
    assert(!result.includes('未核片段'))
    const added=ops(finished).at(-1).action
    assert.equal(added.type,'insert')
    assert.deepEqual([added.entry.start,added.entry.end],ranges[4])
    assert.deepEqual(ops(finished).slice(0,-1),ops(mid))
    await open(finished);await ready();await full();await endScan()
    await score(21,2);assert.deepEqual(await choices(),whole)
    await click('undo');await score(20,2);await has('insight',/1 段未核/)
    await click('redo');await score(21,2)
    console.log('PASS protected times, restore, only missing fifth, 21-2, winning point, undo and redo')

    const short=path.join(dir,'short.mp4')
    fs.writeFileSync(short,require('./full_fixture.cjs').sample('short'),{flag:'wx'})
    await open(null,short);await ready()
    await full();await step('1 / 3');await click('exitReview')
    await limit(9.25);await has('insight',/2 段未核/)
    await has('gapRows',/00:07\.1.*00:09\.25/)
    await click('clearLimit');await has('insight',/3 段未核/)
    await click('undo');await has('insight',/2 段未核/)
    await limit(11.25);await click('scan')
    await p.waitForFunction(()=>document.querySelectorAll('.clip .accept').length===2)
    const stale=await p.locator('.clip .accept').last().elementHandle()
    await limit(6);await stale.evaluate(el=>el.onclick())
    assert(await $('clips').isHidden());assert(await $('issue').isHidden())
    await seek(2);await click('mark')
    assert(await $('limitGame').isDisabled() && await $('clearLimit').isDisabled())
    await seek(4);await click('A');await score(1,0)
    await limit(3);await has('status',/已有记录/)
    await click('clearLimit');await has('fullScan',/^整段找球并核分$/)
    await full();await step('1 / 2');await click('exitReview')
    await score(1,0)
    console.log('PASS clip partial gap, clear and undo, quick bounds, old click, manual and default restored')
    // A valid ledger can still refer to a later time than this recording.
    // Reject it before replacing the current progress, in either open order.
    const {apply,pack,unpack}=globalThis.RallyBook
    const raw=await unpack(fs.readFileSync(endOnly,'utf8'))
    const outside=path.join(dir,'outside.json')
    fs.writeFileSync(outside,await pack(apply(raw,raw.ops.length,{type:'limit',end:156001})),{flag:'wx'})
    await open(scoped);await ready()
    await $('bookFile').setInputFiles(outside)
    await p.waitForFunction(()=>document.querySelector('#status').textContent.includes('与录像不匹配'))
    assert.deepEqual(body(await save('save','retained.json')),body(scoped))
    await p.goto(pathToFileURL(target).href)
    await $('bookFile').setInputFiles(outside)
    await p.waitForFunction(()=>document.querySelector('#insight').textContent.includes('02:36.001'))
    await $('videoFile').setInputFiles(clip)
    await p.waitForFunction(()=>document.querySelector('#status').textContent.includes('画面短于'))
    assert(await $('fullScan').isHidden())
    await has('insight',/02:36\.001/)
    await open()
    await limit(156);await has('insight',/本局终点 02:36/)
    await seek(2);await click('A')
    await begin(7);await has('status',/已有记录/)
    await score(1,0)
    console.log('PASS end exactly at duration, overlong bound in either load order refused, old book retained')
    // TEST-301 / BUG-448. At first both the 13s gap and 12s tail are visible.
    // Their original length still matters after limiting the report view.
    const pair=path.join(dir,'pause.mp4')
    fs.writeFileSync(pair,require('./sideline_fixture.cjs').sample('pause'),{flag:'wx'})
    await open(null,pair);await ready()
    for(const [a,b] of [[0,13],[26,28]]) {
      await seek(a);await click('mark');await seek(b);await click('A')
    }
    await full()
    await p.waitForFunction(()=>document.querySelector('#fullResult').textContent.includes('长段空档 2 段'))
    const protectedGap=async()=>{
      await score(2,0)
      await has('metrics',/最多连得1 分/)
      await has('gapRows',/00:13.*00:26/)
    }
    for (const t of [30.001,30,28]) {
      await limit(t)
      await protectedGap()
    }
    const original=await save('save','gap.json')
    assert.deepEqual(body(original).scanRanges,[[0,19500],[19500,40000]])
    await open(original,pair);await ready()
    await protectedGap()
    assert.match(await report('gap'),/长段空档，未核对.*00:13.*00:26/)
    await click('undo');await protectedGap()
    await click('redo');await protectedGap()
    console.log('PASS original 40s preserves 13s gap at 30.001, 30, 28, reopen and undo')
    assert.deepEqual(errors,[])
  } finally {await browser.close()}
}
run().catch(e=>{console.error(e);process.exitCode=1})

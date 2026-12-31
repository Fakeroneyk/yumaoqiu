// TEST-305. Two independent score sheets on one local video.
'use strict'
const {chromium} = require('playwright')
const assert = require('node:assert/strict')
const path = require('node:path')
const fs = require('node:fs')
const {pathToFileURL} = require('node:url')
const root = path.resolve(__dirname,'../..')
const lab = path.join(root,'.local/305-next')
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
    // A short scan can finish while Playwright waits for the button to stop
    // moving. Activate the visible, enabled cancellation control on its first frame.
    const cancelScan=()=>p.waitForFunction(()=>{
      const b=document.getElementById('fullScan')
      if (!b.checkVisibility({visibilityProperty:true}) || b.matches(':disabled') ||
          !b.textContent.startsWith('取消查找')) return false
      b.click()
      return true
    })
    const report=async name=>fs.readFileSync(await save('export',name+'.txt'),'utf8')
    const body=f=>JSON.parse(fs.readFileSync(f,'utf8')).book
    const closed=()=>p.waitForFunction(()=>document.querySelector('#reviewBox').hidden &&
      !document.querySelector('#fullScan').disabled)
    const switchable=()=>p.waitForFunction(()=>document.querySelector('#nextGame').offsetWidth>0 &&
      !document.querySelector('#nextGame').disabled)
    const restore=async file=>{
      await $('bookFile').setInputFiles(file)
      await p.waitForFunction(()=>!document.querySelector('#restore').disabled && !document.querySelector('video').seeking)
    }
    const player=()=>p.locator('video').evaluateHandle(v=>({v,src:v.currentSrc}))
    const same=async (handle,time)=>{
      await p.waitForFunction(()=>!document.querySelector('video').seeking)
      assert(await handle.evaluate(({v,src})=>v===document.querySelector('video') && v.currentSrc===src && !!src))
      if (time!=null) assert(await handle.evaluate(({v},t)=>v.paused && Math.abs(v.currentTime-t)<.002,time))
    }
    const advance=async name=>{
      const dest=await save('nextGame',name+'.json')
      await $('confirmSave').waitFor({state:'visible'})
      await has('confirmSave',/已保存，开始下一局/)
      return dest
    }
    const fresh=async (h,time)=>{
      await score(0,0);await rows()
      await same(h,time)
      for(const id of ['nextGame','gapList','walkList','fullResult','confirmSave','clearStart']) assert(await $(id).isHidden(),id)
      assert(await $('undo').isDisabled() && await $('redo').isDisabled())
      await has('state',/进度未保存/)
    }
    await open()
    const initial=await player()
    assert(await $('nextGame').isHidden())
    await full()
    for(let i=1;i<=21;i++){
      await step(i+' / 42')
      assert(await $('nextGame').isHidden())
      await click('A')
    }
    await closed();await switchable();await score(21,0)
    const one=await report('first')
    assert.match(one,/我方 21 ∶ 0 对方/)
    assert(!one.includes('未核片段'))
    await has('nextSummary',/02:04\.6/)
    await has('nextGame',/保存/)
    const stale=await advance('unchanged')
    await score(21,0);await same(initial)
    await click('undo')
    await $('confirmSave').evaluate(b=>b.onclick())
    await score(20,0);assert(await $('nextGame').isHidden())
    await click('redo')
    await p.setViewportSize({width:320,height:750})
    assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
    const first=await advance('first')
    await score(21,0)
    assert.equal(body(first).id,body(stale).id)
    assert.deepEqual(ops(first).slice(0,21),ops(stale))
    assert.equal(body(first).scanRanges.length,42)
    await $('confirmSave').evaluate(b=>{b.click();b.onclick()})
    await fresh(initial,124.6)
    await has('openingHint',/03:37\.1/)
    assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
    const oldChoice=await $('acceptOpening').elementHandle()
    await click('dismissOpening')
    await oldChoice.evaluate(b=>b.onclick())
    await fresh(initial,124.6)
    assert(await $('openingHint').isHidden())
    console.log('PASS two-game opening at 03:37.1, narrow, dismiss and stale click leave 0:0 and no edits')
    await p.setViewportSize({width:1366,height:900})
    await has('fullScan',/02:04\.6/)
    await seek(123);await click('B')
    await has('status',/本局起点之后/)
    await click('moreScan');await click('startGame')
    await has('status',/不能早于上一局/)
    await seek(208);await click('startGame');await has('fullScan',/03:28/)
    await click('clearStart');await has('fullScan',/02:04\.6/)
    await click('undo');await click('undo')
    assert(await $('undo').isDisabled())
    await has('fullScan',/02:04\.6/)
    console.log('PASS confirmed first game, export alone and stale confirmation blocked, start and undo protected')
    await full()
    for(let i=1;i<=21;i++){
      await step(i+' / 21')
      if(i===1) await has('reviewAgain',/03:37\.1/)
      await click(i===3?'pending':'B')
    }
    await closed();await score(0,20)
    await has('gapRows',/03:49\.1.*03:52\.6/)
    const partial=await save('save','partial.json')
    assert.notEqual(body(first).id,body(partial).id)
    assert.deepEqual(body(partial).base,{...body(first).base,previousEnd:124600})
    assert.equal(body(partial).scanRanges.length,21)
    assert.deepEqual(body(partial).scanRanges,body(first).scanRanges.slice(21))
    await restore(first);await same(initial);await score(21,0)
    await restore(partial);await same(initial);await score(0,20)
    await full();await step('1 / 1');await has('reviewAgain',/03:49\.1/);await click('B')
    await closed();await score(0,21)
    const second=await save('save','second.json')
    const two=await report('second')
    assert.equal(body(second).id,body(partial).id)
    assert.deepEqual(ops(second).slice(0,-1),ops(partial))
    assert.match(two,/我方 0 ∶ 21 对方/)
    assert.match(two,/本局共 21 条记录，计分 21 条/)
    assert(!two.includes('未核片段'))
    for(const [txt,min,max] of [[one,0,124600],[two,124600,342000]]) {
      const lines=txt.split('逐球记录')[1].trim().split(/\r?\n/)
      assert.equal(lines.length,21)
      for(const line of lines) {
        const times=[...line.matchAll(/0:(\d+):(\d+)\.(\d+)/g)].map(([,m,s,t])=>m*60000+s*1000+Number(t))
        assert(times.length===2 && min<=times[0] && times[0]<times[1] && times[1]<=max,line)
      }
    }
    await open(second);await score(0,21);await rows(...Array(21).fill('B'))
    await has('fullScan',/02:04\.6/)
    await open(first);await score(21,0);await rows(...Array(21).fill('A'))
    console.log('PASS two games one video, 21:0 then 0:21, restore midgame 0:20, both final reports on source timeline')
    // TEST-307. Re-scanning the saved first game changes only the candidate
    // times. Protect those changes until the new file is confirmed.
    const leaving=()=>p.evaluate(()=>!window.dispatchEvent(new Event('beforeunload',{cancelable:true})))
    const prompts=[]
    const refuse=async d=>{prompts.push([d.type(),d.message()]);await d.dismiss()}
    p.on('dialog',refuse)
    assert(!await leaving())
    await full();await cancelScan();await has('status',/查找已取消，手录不变/)
    assert(!await leaving())
    await full()
    await p.waitForFunction(()=>document.querySelector('#fullResult').textContent.includes('没有新的'))
    await switchable();await has('nextGame',/保存/)
    await has('state',/查找结果未保存/)
    assert(await leaving())
    await full();await cancelScan();await has('status',/查找已取消，手录不变/)
    assert(await leaving())
    await click('reset');await score(21,0)
    await restore(second);await score(21,0)
    assert.equal(prompts.length,2)
    for(const [type,msg] of prompts) {
      assert.equal(type,'confirm')
      assert.match(msg,/查找结果/)
    }
    assert(await leaving())
    const rescanned=await advance('rescanned')
    assert.equal(body(rescanned).scanRanges.length,21)
    assert.deepEqual(ops(rescanned),ops(first))
    assert(await leaving())
    await score(21,0)
    await click('confirmSave');await score(0,0)
    assert(await $('openingHint').isHidden())
    await save('save','empty.json')
    await restore(rescanned);await full()
    await p.waitForFunction(()=>document.querySelector('#fullResult').textContent.includes('没有新的'))
    await switchable();await has('nextGame',/接着核/)
    assert(!await leaving())
    await click('reset')
    assert.equal(prompts.length,2)
    assert.equal(await p.locator('video').count(),0)
    p.off('dialog',refuse)
    console.log('PASS changed times protected on reset, restore and leave. Canceled and identical scans preserve state')
    console.log('PASS changed scan evidence requires a fresh confirmation')
    // Player, playback rate and court persist. Marking, editing or scanning
    // in progress must not allow a transition.
    await open()
    const chosen=await player()
    await $('rate').selectOption('1.5')
    await click('moreScan')
    await seek(342);await click('limitGame')
    assert(await $('nextGame').isHidden())
    await seek(5);await click('A')
    await seek(130);await click('limitGame')
    await switchable()
    await click('mark');await has('status',/本局终点/)
    await seek(70);await click('mark');assert(await $('nextGame').isDisabled())
    await $('nextGame').evaluate(b=>b.onclick());await score(1,0)
    await click('mark')
    await p.locator('.adjust').click();assert(await $('nextGame').isHidden())
    await click('cancelTime')
    await click('selectCourt')
    assert(await $('nextGame').isHidden())
    const rect=await $('boardCanvas').boundingBox()
    const width=Math.min(rect.width,rect.height*16/9)
    const point=q=>p.mouse.move(rect.x+rect.width/2+q*width,rect.y+rect.height/2+q*width*9/16)
    await point(-.35);await p.mouse.down();await point(.35);await p.mouse.up()
    await click('applyCourt')
    await full();assert(await $('nextGame').isHidden())
    await $('nextGame').evaluate(b=>b.onclick())
    await cancelScan();await score(1,0);await has('status',/查找已取消，手录不变/)
    const manual=await save('save','manual.json')
    await has('nextGame',/接着核/)
    await $('nextGame').evaluate(b=>{b.click();b.onclick()})
    await fresh(chosen,130)
    assert(await $('clearCourt').isVisible())
    assert.equal(await p.locator('video').evaluate(v=>v.playbackRate),1.5)
    await seek(138);await click('A');await score(1,0)
    await click('moreScan');await seek(144);await click('limitGame')
    const thirdFrom=await save('save','middle.json')
    assert.deepEqual(ops(thirdFrom)[0].action.entry.start,130000)
    await click('nextGame');await fresh(chosen,144)
    const third=await save('save','third.json')
    assert.equal(body(third).base.previousEnd,144000)
    assert.equal(new Set([manual,thirdFrom,third].map(f=>body(f).id)).size,3)
    await restore(manual);await score(1,0);await has('insight',/02:10/)
    console.log('PASS manual end, busy and selection guards, same rate and court, double click, three saved games')
    const late=path.join(dir,'late.json')
    const text=await p.evaluate(async raw=>{
      const {scanRanges,...b}=await RallyBook.unpack(raw)
      return RallyBook.pack(RallyBook.apply(b,b.ops.length,{type:'add',
        entry:{choice:'pending',note:'',start:217100,end:220600}}))
    },fs.readFileSync(first,'utf8'))
    fs.writeFileSync(late,text,{flag:'wx'})
    await restore(late);await score(21,0)
    assert(await $('nextGame').isHidden())
    await click('undo');await switchable()
    await click('redo');assert(await $('nextGame').isHidden())
    console.log('PASS pending entry beyond winning point blocks overlapping new game')
    await open();await full()
    for(let i=1;i<=21;i++) {
      await step(i+' / 42');await click(i===21?'pending':'A')
    }
    await p.waitForFunction(()=>document.getElementById('endGame') && !document.getElementById('repeatHint').inert)
    await click('endGame');await closed();await switchable()
    await has('insight',/1 段未核/)
    await has('nextNotice',/1 段未核/)
    const interrupted=await advance('interrupted')
    await click('confirmSave');await score(0,0)
    await has('openingHint',/03:37\.1/)
    await seek(220.6);await click('B');await score(0,1)
    assert(await $('openingHint').isHidden())
    const later=await save('save','later.json')
    await restore(interrupted);await score(20,0)
    await has('gapRows',/02:01\.1.*02:04\.6/)
    await full();await step('1 / 1');await click('A');await closed();await score(21,0)
    await save('save','repaired.json')
    await restore(later);await score(0,1);await rows('B')
    console.log('PASS skipped last point at long interval, first game repaired without editing second')
    assert.deepEqual(errors,[])
  } finally {await browser.close()}
}
run().catch(e=>{console.error(e);process.exitCode=1})

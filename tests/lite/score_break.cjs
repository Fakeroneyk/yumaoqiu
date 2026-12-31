// TEST-299. Exercise the normal full review, scoreboard and saved ledger.
'use strict'
const assert=require('node:assert/strict')
const fs=require('node:fs')
const path=require('node:path')
const {pathToFileURL}=require('node:url')
const {chromium}=require('playwright')
const makeScore=require('./score_fixture.cjs')
const root=path.resolve(__dirname,'../..')
const lab=path.join(root,'.local/299-score')
fs.mkdirSync(lab,{recursive:true})
const dir=fs.mkdtempSync(path.join(lab,'test-'))
const target=process.argv[2]?path.join(dir,'standalone.html'):path.join(root,'羽迹简版.html')
if (process.argv[2]) fs.copyFileSync(path.resolve(process.argv[2]),target,fs.constants.COPYFILE_EXCL)
console.log(path.basename(dir),path.basename(target))

async function run() {
  const browser=await chromium.launch({channel:'msedge',headless:true,
    args:['--disable-background-networking','--disable-sync','--host-resolver-rules=MAP * ~NOTFOUND']})
  try {
    const p=await browser.newPage({offline:true,acceptDownloads:true,serviceWorkers:'block',viewport:{width:1280,height:900}})
    const files={},errors=[]
    p.on('pageerror',e=>errors.push(e.message))
    p.on('request',r=>{if(!/^(file|blob|data):/.test(r.url())) errors.push('external')})
    p.setDefaultTimeout(18000)
    const $=id=>p.locator('#'+id)
    const click=id=>$(id).click()
    const ready=()=>p.waitForFunction(()=>{
      const v=document.querySelector('video')
      return v && !v.seeking && v.readyState>=2 && !document.querySelector('#A').disabled
    })
    const open=async (kind,saved)=>{
      await p.goto(pathToFileURL(target).href)
      if (saved) {
        await $('bookFile').setInputFiles(saved)
        await p.waitForFunction(()=>!document.querySelector('#restore').disabled)
      }
      files[kind]??=makeScore(dir,kind)
      await $('videoFile').setInputFiles(files[kind])
      await ready()
    }
    const step=async label=>{
      await p.waitForFunction(s=>!document.querySelector('#reviewBox').hidden &&
        document.querySelector('#reviewTitle').textContent==='核分 '+s,label)
      await ready()
      await p.locator('video').evaluate(v=>v.pause())
    }
    const seek=async t=>{
      await p.locator('video').evaluate((v,t)=>{v.pause();v.currentTime=t},t)
      await ready()
    }
    const mark=async (a,b,choice)=>{
      await seek(a);await click('mark');await seek(b);await click(choice)
    }
    const save=async file=>{
      const out=p.waitForEvent('download')
      await click(file.endsWith('.txt')?'export':'save')
      const dest=path.join(dir,file)
      await (await out).saveAs(dest)
      if(await $('confirmSave').isVisible()) await click('confirmSave')
      return dest
    }
    const book=f=>JSON.parse(fs.readFileSync(f,'utf8')).book
    const state=async (a,b,...choices)=>{
      assert.deepEqual(await Promise.all(['home','away'].map(id=>$(id).textContent())),[String(a),String(b)])
      assert.deepEqual(await p.locator('.game select:not(.server)').evaluateAll(all=>all.map(e=>e.value).reverse()),choices)
    }
    const frame=async (side='Left')=>{
      await click('selectBoard')
      await $('boardCanvas').scrollIntoViewIfNeeded()
      const b=await $('boardCanvas').boundingBox()
      const scale=Math.min(b.width/640,b.height/360)
      const x=b.x+(b.width-640*scale)/2,y=b.y+(b.height-360*scale)/2
      await p.mouse.move(x+34*scale,y+26*scale)
      await p.mouse.down()
      await p.mouse.move(x+190*scale,y+86*scale,{steps:5})
      await p.mouse.up()
      await click('board'+side)
    }
    const hint=async ()=>{
      await p.waitForFunction(()=>document.querySelector('#boardHint').dataset.state==='ready')
      return $('boardHint').innerText()
    }
    await open('pair')
    // Independent of the scoreboard, a one-second hold is exactly two
    // quiet comparisons. The image after it must not be the previous one.
    const traces=await p.locator('video').evaluate(async v=>{
      const out=[]
      for (const startMs of [0,250,0]) {
        const {rows,trace}=await RallyMotion.scanWindow(v.currentSrc,
          {startMs,endMs:24000,fixedGrid:true},true)
        out.push({rows,active:trace.filter(s=>s.time>=8000 && s.time<=10500).map(s=>s.amount>=.006)})
      }
      return out
    })
    assert.deepEqual(traces,[0,250,0].map(start=>({rows:[{start,end:24000}],
      active:[true,true,false,false,true,true]})))
    console.log('PASS six sample instants, exact one-second hold, first/last and shifted start')
    await click('fullScan');await step('1 / 1')
    await frame()
    const message=await hint()
    console.log('pair',message)
    assert.match(message,/0∶0.*1∶0.*1∶1/)
    assert.equal(await $('boardBreak').count(),1)
    await state(0,0)
    const position=()=>p.locator('video').evaluate(v=>v.currentTime)
    const none=async ()=>{
      const text=await hint()
      assert.doesNotMatch(text,/可能有多球|建议/)
      assert.equal(await $('boardBreak').count(),0)
      return text
    }
    const first=await $('boardBreak').elementHandle()
    assert.match(message,/附近停顿/)
    assert.equal(await p.locator('.boardProof canvas').count(),3)
    await click('boardMiddle');await ready()
    assert((await position())>=7 && (await position())<7.6)
    await click('boardAfter');await ready()
    assert((await position())>=18 && (await position())<18.6)
    await click('boardBreak');await ready()
    const at=await position()
    assert(at>=8.5 && at<=9.5 && await p.locator('video').evaluate(v=>v.paused))
    await state(0,0)
    await click('exitReview')
    await seek(4);await first.evaluate(b=>b.onclick())
    assert.equal(await position(),4)
    assert(await $('undo').isDisabled())
    const untouched=await save('preview.json')
    assert.deepEqual(book(untouched).ops,[])
    assert(!fs.readFileSync(untouched,'utf8').includes('boardBreak'))
    await open('pair',untouched)
    await click('fullScan');await step('1 / 1')
    assert(await $('clearBoard').isHidden())
    await frame('Right')
    assert.match(await hint(),/0∶0.*1∶0.*1∶1/)
    const stale=await $('boardBreak').elementHandle()
    await click('boardBreak');await ready()
    await seek(9.25)
    await click('splitRally');await step('1 / 2')
    await state(0,0,'pending','pending')
    await none()
    await seek(3);await stale.evaluate(b=>b.onclick())
    assert.equal(await position(),3)
    await click('B');await step('2 / 2')
    await none()
    await click('exitReview')
    const saved=await save('first.json')
    const action=book(saved).ops[0].action
    assert.equal(action.type,'split')
    assert.equal(action.cut,9250)
    await open('pair',saved)
    {
      await state(0,1,'B','pending')
      await click('fullScan');await step('1 / 1')
      await click('A')
      await state(1,1,'B','A')
      const text=fs.readFileSync(await save('finished.txt'),'utf8')
      assert.match(text,/本局共 2 条记录，计分 2 条/)
      assert(!text.includes('未核片段'))
      for (let i=0;i<3;i++) await click('undo')
      await state(0,0)
      await click('redo');await state(0,0,'pending','pending')
    }
    console.log('PASS evidence, preview only, right side, adjust, split, stale, rescan second, report, undo/redo')

    await open('twiceLeft')
    await p.setViewportSize({width:375,height:830})
    await click('fullScan');await step('1 / 1')
    await frame()
    assert.match(await hint(),/0∶0.*1∶0.*2∶0/)
    assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
    await click('boardBreak');await ready()
    await click('splitRally');await step('1 / 2')
    await state(0,0,'pending','pending')
    await click('exitReview')
    await click('undo');await state(0,0)
    await p.setViewportSize({width:1280,height:900})

    for (const kind of ['rollback','masked','blink','lateCut','single','flash','jump','blank']) {
      await open(kind)
      await mark(.5,kind==='flash'||kind==='jump'||kind==='blank'?11.8:23.8,'pending')
      await click('issue');await step('1 / 1')
      await frame()
      const msg=await none()
      console.log(kind,msg)
      if (kind==='masked'||kind==='lateCut') assert.match(msg,/不清|变化较大/)
      if (kind==='rollback'||kind==='blink'||kind==='jump') assert.match(msg,/不稳定/)
      await state(0,0,'pending')
      await click('exitReview')
    }
    console.log('PASS same-side gains, narrow, rejection cases')

    // The seven delayed samples would suggest the other side after a
    // correction at the end. Never ignore the conflicting inside reading.
    for (const kind of ['confirmed','swap']) {
      await open(kind)
      await mark(.5,16,'pending')
      await click('issue');await step('1 / 1');await frame()
      const text=await hint()
      console.log(kind,text)
      if (kind==='confirmed') assert.match(text,/建议我方/)
      else assert.match(text,/不稳定/)
      await state(0,0,'pending')
      await click('exitReview')
    }

    // Do not use a change at 18s from the following candidate.
    await open('pair')
    await mark(.5,18,'pending');await mark(18,23,'pending')
    await click('issue');await step('1 / 2');await frame()
    await none()
    await click('pending');await step('2 / 2')
    assert.match(await none(),/上一球/)
    await state(0,0,'pending','pending')
    await open('pair')
    await mark(.25,1.25,'A');await mark(2,24,'pending')
    await click('issue');await step('1 / 1');await frame()
    assert.match(await none(),/牌面 0∶0.*已记比分 1∶0.*我方少 1 分/)
    await click('boardBefore');await ready()
    assert.equal(await position(),2.08)
    await state(1,0,'A','pending')

    await open('pair')
    await mark(.5,23,'pending')
    await click('issue');await step('1 / 1');await frame()
    await click('clearBoard')
    await frame()
    assert.match(await hint(),/可能有多球/)
    const old=await $('boardBreak').elementHandle()
    await seek(2);await click('selectBoard')
    await old.evaluate(b=>b.onclick());assert.equal(await position(),2)
    await click('selectBoard')
    await click('exitReview')
    await state(0,0,'pending')
    assert.equal(await $('boardHint').textContent(),'')
    await click('issue');await step('1 / 1');await frame()
    await hint()
    await click('boardBreak');await ready();await click('splitRally');await step('1 / 2')
    await click('exitReview')
    const marked=book(await save('marked.json'))
    assert.equal(marked.ops.at(-1).action.id,1)
    await click('undo');await state(0,0,'pending')
    await click('issue');await step('1 / 1');await frame()
    await click('exitReview')
    await open('single')
    await click('fullScan');await step('1 / 1')
    assert.equal(await $('boardHint').textContent(),'')
    await state(0,0)
    console.log('PASS neighbour, prior, manual record ID, framing, cancelled and offline')

    // TEST-311. A single wrong reading must not turn into a correction.
    await open('flash')
    await mark(3.5,6.5,'pending')
    await click('issue');await step('1 / 1');await frame()
    assert.match(await none(),/不够稳定/)
    assert.equal(await $('boardBefore').count(),0)
    await state(0,0,'pending')
    await open('pair')
    await mark(8,15,'pending')
    await click('issue');await step('1 / 1');await frame()
    assert.match(await none(),/牌面 1∶0.*已记比分 0∶0.*我方多 1 分/)
    await click('boardBefore');await ready()
    assert.equal(await position(),8.08)
    await state(0,0,'pending')

    // A future point must not affect the comparison at the current rally.
    await open('game')
    await mark(.5,3,'B');await mark(5.5,8,'pending');await mark(9.5,11.5,'B')
    await click('issue');await step('1 / 1');await frame()
    assert.match(await none(),/我方多 1 分.*对方少 1 分/)
    await frame('Right')
    // The updated reading at 8.5 s cannot be confirmed before 9.42 s.
    assert.match(await none(),/不稳定/)
    await state(0,2,'B','pending','B')

    await open('game')
    await mark(.5,3,'B');await mark(5.5,8,'pending');await mark(10,11.5,'B')
    const original=await save('previous.json')
    await p.setViewportSize({width:320,height:780})
    await click('issue');await step('1 / 1');await frame()
    assert.match(await none(),/牌面 1∶0.*已记比分 0∶1.*我方多 1 分.*对方少 1 分.*左右/)
    assert.equal(await p.locator('#boardHint canvas').count(),1)
    assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
    const priorProof=await $('boardBefore').elementHandle()
    await click('boardBefore');await ready()
    assert.equal(await position(),5.58)
    await state(0,2,'B','pending','B')
    await frame('Right')
    assert.match(await hint(),/建议我方/)
    await seek(7);await priorProof.evaluate(b=>b.onclick())
    assert.equal(await position(),7)
    await click('clearBoard');await click('exitReview');await ready()
    const unchanged=await save('viewed.json')
    assert.deepEqual(fs.readFileSync(unchanged),fs.readFileSync(original))
    await p.setViewportSize({width:1280,height:900})
    await p.locator('.game select:not(.server)').last().selectOption('A')
    await state(1,1,'A','pending','B')
    await click('issue');await step('1 / 1');await frame()
    assert.match(await hint(),/建议对方/)
    await click('B');await ready()
    await state(1,2,'A','B','B')
    const corrected=await save('corrected.json')
    await open('game',corrected)
    await state(1,2,'A','B','B')
    assert.match(fs.readFileSync(await save('corrected.txt'),'utf8'),/我方 1 ∶ 2 对方/)
    await click('undo');await state(1,1,'A','pending','B')
    await click('undo');await state(0,2,'B','pending','B')
    await click('redo');await click('redo');await state(1,2,'A','B','B')
    console.log('PASS stable score difference, opposite deltas, side swap, stale proof, adjust and reopen')

    // REQ-S01. Seed a historical partial ledger via the normal file reader.
    // The app sees only a recording and user decisions, never the expected total.
    await open('final')
    const seed=await save('seed.json')
    const data=await p.evaluate(async text=>{
      let input=await RallyBook.unpack(text)
      for(let i=0;i<38;i++) {
        const choice=i===37?'pending':i<34 && i%2?'B':'A'
        const start=i===37?8000:i*200
        const end=i===37?10000:start+180
        input=RallyBook.apply(input,i,{type:'add',entry:{choice,start,end,note:''}})
      }
      return RallyBook.pack(input)
    },fs.readFileSync(seed,'utf8'))
    const partial=path.join(dir,'partial.json')
    fs.writeFileSync(partial,data,{flag:'wx'})
    await open('final',partial)
    await click('issue');await step('1 / 1');await frame()
    const mismatch=await none()
    assert.match(mismatch,/牌面 21∶18.*已记比分 20∶17.*双方各多 1 分.*合计多 2 分/)
    assert.doesNotMatch(mismatch,/漏球|漏记|已结束|已对平/)
    await click('boardBefore');await ready()
    assert.equal(await position(),8.08)
    await click('exitReview');await ready()
    assert.deepEqual(fs.readFileSync(await save('remains.json')),fs.readFileSync(partial))
    const report=fs.readFileSync(await save('partial.txt'),'utf8')
    assert.match(report,/我方 20 ∶ 17 对方/)
    assert.match(report,/计分 37 条/)
    assert.doesNotMatch(report,/21∶18|21 ∶ 18/)
    console.log('PASS board 21-18 vs recorded 20-17, 37 points plus one pending, same progress')
    assert.deepEqual(errors,[])
  } finally {await browser.close()}
}
run().catch(e=>{console.error(e);process.exitCode=1})

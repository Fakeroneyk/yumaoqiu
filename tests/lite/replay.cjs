// TEST-275. Decoded synthetic clips, in an offline player.
'use strict'
const assert = require('node:assert/strict')
const path = require('node:path')
const fs = require('node:fs')
const {pathToFileURL} = require('node:url')
const {chromium} = require('playwright')
const {sample} = require('./replay_fixture.cjs')
const root = path.resolve(__dirname,'../..')
const lab = path.join(root,'.local/275-replay')
fs.mkdirSync(lab,{recursive:true})
const dir = fs.mkdtempSync(path.join(lab,'test-'))
let target = path.join(root,'羽迹简版.html')
if (process.argv[2]) {
  target = path.join(dir,'standalone.html')
  fs.copyFileSync(path.resolve(process.argv[2]),target,fs.constants.COPYFILE_EXCL)
}
async function run() {
  const browser = await chromium.launch({channel:'msedge',headless:true,
    args:['--disable-background-networking','--disable-sync','--host-resolver-rules=MAP * ~NOTFOUND']})
  try {
    const ctx = await browser.newContext({acceptDownloads:true,serviceWorkers:'block',offline:true,
      viewport:{width:1366,height:900}})
    const errors = []
    await ctx.route('**/*',route=>{
      if (/^(file|blob|data):/.test(route.request().url())) return route.continue()
      errors.push('unexpected network'); return route.abort()
    })
    const p = await ctx.newPage()
    p.on('pageerror',err=>errors.push(err.message))
    p.setDefaultTimeout(15000)
    const $ = id => p.locator('#'+id)
    const click = id => $(id).click()
    const check = async (id,re) => assert.match(await $(id).textContent(),re,id)
    const open = async kind => {
      const file = path.join(dir,kind+'.mp4')
      if (!fs.existsSync(file)) fs.writeFileSync(file,sample(kind),{flag:'wx'})
      await p.goto(pathToFileURL(target).href)
      await $('videoFile').setInputFiles(file)
      await $('fullScan').waitFor({state:'visible'})
      await p.waitForFunction(()=>!document.getElementById('fullScan').disabled)
    }
    console.log(path.basename(dir),path.basename(target))
    const samples = {}
    for (const kind of ['exact','offset','light','near','reverse','other','triple','chain','seam','still','short']) {
      await open(kind)
      samples[kind] = await p.locator('video').evaluate(async v=>{
        const endMs = Math.floor(v.duration*1000)
        const area = RallyMotion.court(v,{x:76,y:43,w:232,h:130})
        const full = await RallyMotion.scanAll(v.currentSrc,{endMs})
        const cropped = await RallyMotion.scanAll(v.currentSrc,{endMs,area})
        return {full,cropped}
      })
      console.log(kind,JSON.stringify(samples[kind]))
      // The first comparison starts partway through an active half-second.
      if (['exact','offset','near','reverse'].includes(kind)) {
        const starts = [2001,2250,2499]
        const shifted = await p.locator('video').evaluate(async (v,starts)=>{
          const endMs = Math.floor(v.duration*1000)
          const results = []
          for (const startMs of starts) {
            results.push(await RallyMotion.scanAll(v.currentSrc,{startMs,endMs}))
          }
          return results
        },starts)
        for (const [i,rows] of shifted.entries()) {
          const label = kind+' start '+starts[i]
          assert.equal(rows.length,2,label)
          assert(rows[0].start >= starts[i],label)
          assert.deepEqual(rows[1].repeatOf,['exact','offset'].includes(kind)?rows[0]:undefined,label)
        }
      }
    }
    for (const mode of ['full','cropped']) {
      const rows = kind=>samples[kind][mode]
      for (const [kind,indexes] of Object.entries({
        exact:[1],offset:[1],light:[1],triple:[2],seam:[1],chain:[1,2],
        reverse:[],near:[],other:[],still:[],short:[]
      })) {
        const found=rows(kind)
        assert.equal(found.length,kind==='still'?0:['chain','triple'].includes(kind)?3:2,kind)
        for (const [i,part] of found.entries()) {
          assert.equal(!!part.repeatOf,indexes.includes(i),mode+' '+kind+' '+i)
          if (part.repeatOf) {
            assert.deepEqual(part.repeatOf,found[0])
            assert(part.repeatOf.end<=part.start)
          }
          assert(!part.walk && !part.grid && !part.motion)
        }
      }
    }
    console.log('PASS exact, offset, light, intervening play, first reference, seam, same court and negative cases')
    const step = async (n,total,repeat=false) => {
      await p.waitForFunction(text=>{
        const v=document.querySelector('video')
        return !document.querySelector('#reviewBox').hidden &&
          document.querySelector('#reviewTitle').textContent.endsWith(text) &&
          !document.querySelector('#mark').disabled && !v.seeking && v.readyState>=2
      },n+' / '+total)
      assert.equal(await $('repeatHint').isVisible(),repeat)
      for (const id of ['A','B']) assert.equal(await $(id).isDisabled(),repeat)
      assert.equal(await $('selectBoard').isVisible(),!repeat)
    }
    const score = async (a,b) => {
      assert.equal(await $('home').textContent(),String(a))
      assert.equal(await $('away').textContent(),String(b))
    }
    const save = async (id,name) => {
      const wait=p.waitForEvent('download')
      await click(id)
      const file=path.join(dir,name)
      await (await wait).saveAs(file)
      if (id==='save') await click('confirmSave')
      return file
    }
    const seek = async t => {
      await p.locator('video').evaluate((v,t)=>{v.pause();v.currentTime=t},t)
      await p.waitForFunction(()=>!document.querySelector('video').seeking)
    }
    const decisions = () => p.locator('#rows select').evaluateAll(all=>all.map(s=>s.value))
    const savedOps = file => JSON.parse(fs.readFileSync(file,'utf8')).book.ops
    await open('exact'); await click('fullScan'); await step(1,2)
    await click('A'); await step(2,2,true)
    await score(1,0); await check('originalClip',/00:01/)
    await p.screenshot({path:path.join(dir,'repeat.png')})
    await p.evaluate(()=>{
      window.staleNew=document.getElementById('newRally')
      window.staleCompare=document.getElementById('originalClip')
      for (const id of ['A','B']) document.getElementById(id).onclick()
    })
    await score(1,0); await check('count',/已记 1 球/)
    await click('originalClip')
    await p.waitForFunction(()=>{
      const v=document.querySelector('video')
      return !v.seeking && v.currentTime>=1.6 && v.currentTime<6.6
    })
    for (const id of ['A','B','mark','pending']) assert(await $(id).isDisabled(),id)
    await click('reviewAgain'); await step(2,2,true)
    await p.evaluate(()=>{staleNew.click();staleCompare.click()})
    await step(2,2,true)
    assert(await p.locator('video').evaluate(v=>v.currentTime>=9.6))
    await click('mark')
    await score(1,0); await check('count',/已记 1 球/)
    assert.deepEqual(await decisions(),['replay','A'])
    const report=fs.readFileSync(await save('export','excluded.txt'),'utf8')
    assert.match(report,/我方 1 ∶ 0 对方/)
    assert.match(report,/不计分.*对照 00:01/)
    const saved=await save('save','excluded.json')
    const ops=savedOps(saved)
    assert.deepEqual(ops.map(o=>o.action.entry.choice),['A','replay'])
    assert.doesNotMatch(fs.readFileSync(saved,'utf8'),/grid|zones|motion|repeatOf|blob:/)
    await click('reset')
    await $('bookFile').setInputFiles(saved)
    await p.waitForFunction(()=>!document.querySelector('#restore').disabled)
    await $('videoFile').setInputFiles(path.join(dir,'exact.mp4'))
    await $('fullScan').waitFor({state:'visible'})
    await click('fullScan')
    await p.waitForFunction(()=>document.querySelector('#fullResult').textContent.includes('没有新的'))
    await score(1,0)
    await click('undo'); await click('fullScan'); await step(1,1,true)
    await click('originalClip'); await click('newRally')
    await step(1,1)
    assert(await p.locator('video').evaluate(v=>v.currentTime>=9.6))
    await $('B').evaluate(b=>{b.click();b.click()})
    await score(1,1); assert.deepEqual(await decisions(),['B','A'])
    await click('undo'); await score(1,0)
    await click('redo'); await score(1,1)
    console.log('PASS comparison, guarded scoring, exclude, report, reopen, original on file, explicit override, undo')
    await open('chain'); await click('fullScan'); await step(1,3)
    await click('pending'); await step(2,3,true); await click('newRally'); await step(2,3)
    await click('B'); await step(3,3,true); await check('originalClip',/00:01/)
    await p.setViewportSize({width:320,height:750})
    assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
    await $('repeatHint').scrollIntoViewIfNeeded()
    await p.screenshot({path:path.join(dir,'small.png')})
    await click('pending'); await score(0,1)
    assert.deepEqual(await decisions(),['B'])
    await p.setViewportSize({width:1366,height:900})
    await open('near'); await click('fullScan'); await step(1,2)
    await click('A'); await step(2,2); await click('B'); await score(1,1)
    console.log('PASS skipped original, first reference, no override leak, narrow screen, similar but new rally')
    await open('offset')
    await seek(5); await click('A')
    await seek(10); await click('mark'); await seek(14); await click('pending')
    await click('fullScan'); await step(1,1,true)
    await check('reviewAgain',/第 2 条/)
    await click('pending'); await check('issue',/1 球待确认/)
    await click('issue'); await step(1,1,true)
    await click('mark')
    const corrected=savedOps(await save('save','pending.json'))
    assert.equal(corrected.length,3)
    assert.equal(corrected[2].action.type,'edit')
    assert.equal(corrected[2].action.id,2)
    assert.deepEqual(corrected[2].action.entry,{...corrected[1].action.entry,choice:'replay'})
    await score(1,0)
    await click('reset'); await $('videoFile').setInputFiles(path.join(dir,'near.mp4'))
    await $('fullScan').waitFor({state:'visible'})
    await seek(11); await click('pending'); await click('issue'); await step(1,1)
    await click('exitReview')
    console.log('PASS pending ID and note, return to pending, new game and offline')
    assert.deepEqual(errors,[])
  } finally { await browser.close() }
}
run().catch(e=>{console.error(e);process.exitCode=1})

// TEST-293. A suggested time is not a split or a point.
'use strict'
const {chromium} = require('playwright')
const assert = require('node:assert/strict')
const path = require('node:path')
const fs = require('node:fs')
const {pathToFileURL} = require('node:url')
const root = path.resolve(__dirname,'../..')
const lab = path.join(root,'.local/293-valley')
fs.mkdirSync(lab,{recursive:true})
const dir = fs.mkdtempSync(path.join(lab,'test-'))
const target = process.argv[2] ? path.join(dir,'standalone.html') : path.join(root,'羽迹简版.html')
if (process.argv[2]) fs.copyFileSync(path.resolve(process.argv[2]),target,fs.constants.COPYFILE_EXCL)
const {sample}=require('./valley_fixture.cjs')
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
    const rows = async (...choices)=>assert.deepEqual(
      await p.locator('.game select:not(.server)').evaluateAll(items=>items.map(el=>el.value).reverse()),choices)
    const open = async (saved,file=files.break)=>{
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
      if (await $('confirmSave').isVisible()) await click('confirmSave')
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
    const files={}
    for (const kind of ["break","continuous","brief","edge","cut","light","walk","turn","seam"]) {
      files[kind]=path.join(dir,kind+'.mp4')
      fs.writeFileSync(files[kind],sample(kind),{flag:'wx'})
    }
    for (const [kind,file] of Object.entries(files)) {
      await open(null,file)
      const rows=await p.locator('video').evaluate(async v=>{
        const endMs=Math.floor(v.duration*1000)
        const found=await RallyMotion.scanAll(v.currentSrc,{endMs})
        const queue=RallyMotion.reviewQueue(found,[])
        const pending={id:1,choice:'pending',start:found[0].start,end:found[0].end}
        const protectedRows=RallyMotion.reviewQueue(found,[pending])
        if (protectedRows[0]!==pending || protectedRows[0].splitAt!=null) throw Error('manual row')
        return queue
      })
      console.log(kind,JSON.stringify(rows))
      if (kind==='break' || kind==='seam') {
        const t=kind==='break'?19000:120000
        assert.equal(rows.length,1)
        assert.equal(rows[0].splitAt,t,kind)
        assert(rows[0].start<t && rows[0].end>t)
      } else assert(rows.every(r=>!Object.hasOwn(r,'splitAt')),kind)
    }
    await open()
    await click('fullScan'); await step('1 / 1')
    await has('lookBreak',/00:19/)
    await seek(4)
    await click('selectBoard')
    assert(await $('lookBreak').isDisabled())
    await $('lookBreak').evaluate(b=>b.onclick())
    await click('selectBoard')
    assert(await p.locator('video').evaluate(v=>v.currentTime===4))
    const stale=await $('lookBreak').elementHandle()
    await click('lookBreak')
    await p.waitForFunction(()=>{
      const v=document.querySelector('video')
      return v.paused && !v.seeking && v.currentTime===19 && !document.querySelector('#splitRally').disabled
    })
    await has('state',/本机复盘/)
    await rows(); await score(0,0); await has('reviewTitle',/1 \/ 1/)
    await click('exitReview')
    assert.equal(await $('lookBreak').count(),0)
    assert(await $('undo').isDisabled())
    const unedited=await save('save','preview.json')
    assert.deepEqual(ops(unedited),[])
    assert(!fs.readFileSync(unedited,'utf8').includes('splitAt'))
    await seek(5)
    await stale.evaluate(b=>b.onclick())
    assert.equal(await p.locator('video').evaluate(v=>v.currentTime),5)
    await p.setViewportSize({width:370,height:820})
    await click('fullScan'); await step('1 / 1')
    assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
    await click('lookBreak'); await step('1 / 1')
    await seek(19.5)
    await click('splitRally'); await step('1 / 2')
    assert.equal(await $('lookBreak').count(),0)
    await rows('pending','pending'); await score(0,0)
    await click('exitReview')
    const saved=await save('save','divided.json')
    assert.deepEqual(ops(saved).map(o=>o.action),[{type:'split',id:null,start:0,cut:19500,end:40000}])
    assert(!fs.readFileSync(saved,'utf8').includes('splitAt'))
    await open(saved)
    await click('fullScan'); await step('1 / 2')
    await rows('pending','pending'); await score(0,0)
    assert.equal(await $('lookBreak').count(),0)
    await click('exitReview'); await click('undo'); await rows()
    await click('redo'); await rows('pending','pending')
    await score(0,0)
    await open(null,files.continuous)
    await click('fullScan'); await step('1 / 1')
    assert.equal(await $('lookBreak').count(),0)
    assert(await $('splitRally').isEnabled())
    assert.deepEqual(errors,[])
    console.log('PASS preview alone, stale, framing, adjust, narrow, split, save, restore, undo/redo, no score, offline')
  } finally { await browser.close() }
}
run().catch(e=>{console.error(e);process.exitCode=1})

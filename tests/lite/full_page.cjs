// TEST-269. Use generated clips, real playback and downloaded reports.
'use strict'
const assert = require('node:assert/strict')
const path = require('node:path')
const fs = require('node:fs')
const {pathToFileURL} = require('node:url')
const {chromium} = require('playwright')
const {sample} = require('./full_fixture.cjs')
const root = path.resolve(__dirname,'../..')
const lab = path.join(root,'.local/269-page')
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
    p.on('console',m=>{if (m.type()==='error') console.log('browser',m.text().slice(0,70))})
    const $ = id => p.locator('#'+id)
    const click = id => $(id).click()
    const check = async (id,re) => assert.match(await $(id).textContent(),re,id)
    const score = async (a,b) => assert.deepEqual([await $('home').textContent(),await $('away').textContent()],[String(a),String(b)])
    const open = async (name = 'short', saved) => {
      const file = path.join(dir,name+'.mp4')
      if (!fs.existsSync(file)) fs.writeFileSync(file,sample(name),{flag:'wx'})
      await p.goto(pathToFileURL(target).href)
      if (saved) {
        await $('bookFile').setInputFiles(saved)
        await p.waitForFunction(()=>!document.getElementById('restore').disabled)
      }
      await $('videoFile').setInputFiles(file)
      await $('fullScan').waitFor({state:'visible'})
      await p.waitForFunction(()=>!document.getElementById('fullScan').disabled)
    }
    const at = async t => {
      await p.locator('video').evaluate((v,t)=>{v.pause();v.currentTime=t},t)
      await p.waitForFunction(()=>!document.querySelector('video').seeking)
    }
    const download = async (id,name) => {
      const wait = p.waitForEvent('download')
      await click(id)
      const file = path.join(dir,name)
      await (await wait).saveAs(file)
      if (id==='save') await click('confirmSave')
      return file
    }
    const step = async (number,total) => {
      await p.waitForFunction(text=>{
        const v=document.querySelector('video')
        return !document.querySelector('#reviewBox').hidden &&
          document.querySelector('#reviewTitle').textContent.endsWith(text) &&
          !document.querySelector('#A').disabled && !v.seeking && v.readyState>=2
      },number+' / '+total).catch(async error=>{
        console.log(await $('status').textContent(),await $('reviewTitle').textContent(),await $('fullResult').textContent())
        throw error
      })
    }
    const ops = file => JSON.parse(fs.readFileSync(file,'utf8')).book.ops
    console.log(path.basename(dir),path.basename(target))
    await open()
    await p.screenshot({path:path.join(dir,'start.png')})
    await click('fullScan'); await step(1,3)
    await check('count',/^已记 0 球$/)
    await check('state',/本机复盘/)
    await p.screenshot({path:path.join(dir,'first.png')})
    await at(0.25)
    assert(await p.locator('video').evaluate(v=>v.paused && v.currentTime<1))
    await click('A'); await check('status',/离开/)
    await score(0,0)
    await click('reviewAgain'); await step(1,3)
    await $('A').evaluate(b=>{b.click();b.click()})
    await step(2,3); await score(1,0); await click('pending')
    await step(3,3); await check('count',/^已记 1 球$/); await click('B')
    await score(1,1)
    await check('fullResult',/本次已核对 2 条.*跳过 1/)
    await check('insight',/本局共 2 条记录，计分 2 条。/)
    await p.screenshot({path:path.join(dir,'report.png'),fullPage:true})
    const report = fs.readFileSync(await download('export','first.txt'),'utf8')
    assert.match(report,/本局共 2 条记录，计分 2 条。/)
    assert(report.includes('跳过 1') && report.includes('我方 1 ∶ 1 对方'))
    const file = await download('save','first.json')
    const entries = ops(file)
    assert.deepEqual(entries.map(x=>x.action.entry.choice),['A','B'])
    console.log('PASS first review, away from clip, double click, skip, 1-1 report, save')
    await open('short',file)
    await click('fullScan'); await step(1,1)
    await check('reviewAgain',/00:07/)
    await click('A'); await score(2,1)
    await check('fullResult',/本次已核对 1 条/)
    await check('insight',/本局共 3 条记录，计分 3 条。/)
    const resumed = fs.readFileSync(await download('export','resumed.txt'),'utf8')
    assert.match(resumed,/本局共 3 条记录，计分 3 条。/)
    assert.match(resumed,/本次已核对 1 条/)
    await click('undo'); await score(1,1)
    await check('insight',/本局共 2 条记录，计分 2 条。/)
    assert(await $('fullResult').isHidden())
    await click('redo'); await score(2,1)
    await check('insight',/本局共 3 条记录，计分 3 条。/)
    const revised = ops(await download('save','second.json'))
    assert.deepEqual(revised.slice(0,2),entries)
    assert.equal(revised[2].action.type,'insert')
    await click('fullScan')
    await p.waitForFunction(()=>document.querySelector('#fullResult').textContent.includes('没有新'))
    await score(2,1)
    console.log('PASS only missing segment offered, insertion, undo, redo, rescan')
    await open()
    await at(7); await click('mark'); assert(await $('fullScan').isDisabled())
    await at(11); await click('pending')
    await click('fullScan'); await step(1,3); await click('mark')
    await step(2,3); await check('reviewAgain',/第 2 条/)
    await click('B'); await step(3,3); await click('exitReview')
    await check('fullResult',/本次已核对 2 条.*未核 1/); await score(0,1)
    await check('insight',/本局共 2 条记录，计分 1 条，不计分 1 条。/)
    const edits = ops(await download('save','previous.json'))
    assert.deepEqual(edits.map(o=>o.action.type),['add','insert','edit'])
    assert.equal(edits.at(-1).action.entry.start,7000)
    assert.equal(edits.at(-1).action.entry.end,11000)
    assert.equal(edits[1].action.entry.choice,'replay')
    console.log('PASS preserve timing, ignore, revise old pending, exit early')
    await open('multi')
    await $('fullScan').evaluate(b=>{b.click();b.click()})
    await check('fullResult',/已取消/)
    assert(await $('reviewBox').isHidden())
    await click('fullScan'); await step(1,4)
    await click('pending')
    await p.waitForFunction(()=>document.querySelector('#sameGame') && !document.querySelector('#repeatHint').inert)
    assert(await $('A').isDisabled() && await $('pending').isDisabled())
    await check('endGame',/00:04\.6/)
    await click('sameGame'); await step(2,4); await check('reviewAgain',/01:53.*02:06/)
    await p.setViewportSize({width:320,height:750})
    assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
    await click('exitReview')
    await check('count',/^已记 0 球$/)
    await open('many')
    await click('fullScan'); await step(1,13); await click('exitReview')
    await check('fullResult',/未核 13/)
    await click('reset')
    assert(await $('fullResult').isHidden())
    await open()
    for (const [time,key] of [[2,'A'],[4,'let'],[6,'pending'],[8,'pending']]) {
      await at(time); await click(key)
    }
    await click('issue'); await step(1,2); await click('mark'); await step(2,2); await click('exitReview')
    const mixed = '本局共 4 条记录，计分 1 条，重发 1 条，不计分 1 条，待确认 1 条。'
    await check('insight',new RegExp(mixed))
    const text = fs.readFileSync(await download('export','mixed.txt'),'utf8')
    assert(text.includes(mixed) && !text.includes('本次已核对'))
    await score(1,0)
    assert.deepEqual(errors,[])
    console.log('PASS cancel, three windows, cross-boundary, 13 candidates, narrow layout and offline')
  } finally {await browser.close()}
}
run().catch(error=>{console.error(error);process.exitCode=1})

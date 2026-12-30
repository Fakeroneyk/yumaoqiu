// TEST-273. Decoded synthetic clips, in an offline player.
'use strict'
const assert = require('node:assert/strict')
const path = require('node:path')
const fs = require('node:fs')
const {pathToFileURL} = require('node:url')
const {chromium} = require('playwright')
const {sample} = require('./walk_fixture.cjs')
const root = path.resolve(__dirname,'../..')
const lab = path.join(root,'.local/273-walk')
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
    for (const kind of ['walk','bridge','rally','reverse','diagonal','same','short','occluded','seam','edges','turn','longTurn','twice']) {
      await open(kind)
      samples[kind] = await p.locator('video').evaluate(async v=>{
        const endMs = Math.floor(v.duration*1000)
        const area = RallyMotion.court(v,{x:76,y:43,w:232,h:130})
        const full = await RallyMotion.scanAll(v.currentSrc,{endMs})
        const cropped = await RallyMotion.scanAll(v.currentSrc,{endMs,area})
        return {full,cropped}
      })
      console.log(kind,JSON.stringify(samples[kind]))
    }
    for (const scope of ['full','cropped']) {
      const rows = name => samples[name][scope]
      for (const kind of Object.keys(samples)) {
        let end=0
        for (const row of rows(kind)) {
          assert(Number.isSafeInteger(row.start) && row.start>=end && row.start<row.end,kind)
          assert(Number.isSafeInteger(row.end))
          end=row.end
        }
      }
      for (const kind of ['walk','diagonal','reverse','seam']) {
        assert.equal(rows(kind).length,1)
        assert.equal(rows(kind)[0].walk,true,kind)
      }
      const [seam]=rows('seam')
      assert(seam.start<116000 && seam.end>122000)
      for (const kind of ['rally','same','occluded']) {
        assert.deepEqual(rows(kind).map(row=>!!row.walk),[false,false],kind)
      }
      assert.deepEqual(rows('short').map(row=>!!row.walk),[false])
      for (const name of ['turn','longTurn']) assert.deepEqual(rows(name).map(row=>!!row.walk),[false],name)
      assert.deepEqual(rows('twice').map(row=>!!row.walk),[true,true],'twice')
      assert.deepEqual(rows('edges').map(row=>!!row.walk),[false,true,false],'edges')
      const [first,middle,last]=rows('bridge')
      assert.deepEqual(rows('bridge').map(row=>!!row.walk),[false,true,false])
      assert(first.start<=1500 && first.end>=4000 && first.end===middle.start)
      assert(last.start<=11000 && last.end>=13500 && last.start===middle.end)
      assert(middle.start<=5000 && middle.end>=10000)
    }
    console.log('PASS separate rallies, whole and cropped, steady path, reversal, short burst, occlusion and seam')
    const finish = async () => {
      await click('fullScan')
      await p.waitForFunction(()=>!document.querySelector('#fullScan').textContent.includes('取消'))
    }
    const step = async (n,total) => {
      await p.waitForFunction(text=>{
        const video=document.querySelector('video')
        return !document.querySelector('#reviewBox').hidden &&
          document.querySelector('#reviewTitle').textContent.endsWith(text) &&
          !document.querySelector('#A').disabled && !video.seeking && video.readyState>=2
      },n+' / '+total)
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
    const report = async name => fs.readFileSync(await save('export',name+'.txt'),'utf8')
    const summary = p.locator('#walkList summary'), add = p.locator('#walkList .accept').first()
    const reveal = async n => {
      assert(await $('walkList').isVisible())
      assert.match(await summary.textContent(),new RegExp('疑似走动 '+n+' 段'))
      if (!(await $('walkList').evaluate(el=>el.open))) await summary.click()
      assert.equal(await $('walkRows').locator('.accept').count(),n)
    }
    const seek = async t => {
      await p.locator('video').evaluate((v,t)=>{v.pause();v.currentTime=t},t)
      await p.waitForFunction(()=>!document.querySelector('video').seeking)
    }
    await open('bridge')
    await click('moreScan'); await click('scan')
    await $('clips').waitFor({state:'visible'})
    assert.equal(await p.locator('#clips .clip').count(),1)
    await finish(); await step(1,2)
    assert(await $('walkList').isHidden())
    await check('reviewAgain',/00:00.*00:04/)
    await click('selectBoard')
    const b = await $('boardCanvas').boundingBox()
    await p.mouse.move(b.x+5,b.y+5); await p.mouse.down()
    await p.mouse.move(b.x+145,b.y+58); await p.mouse.up()
    await click('boardLeft')
    await check('boardHint',/前后画面不足/)
    await click('A'); await step(2,2)
    await check('reviewAgain',/00:10.*00:14/)
    await check('boardHint',/还有上一球待确认/)
    await click('B')
    await reveal(1); await score(1,1)
    await check('fullResult',/已核对 2 条.*疑似走动 1 段/)
    const initial=await report('before')
    assert.match(initial,/疑似走动，未核对.*0:00:04.400.*0:00:10.600/)
    await $('walkList').scrollIntoViewIfNeeded()
    await p.screenshot({path:path.join(dir,'report.png')})
    await p.locator('#walkRows button').first().click()
    await p.waitForFunction(()=>{const v=document.querySelector('video')
      return !v.paused && !v.seeking && v.currentTime>=4.39 && v.currentTime<10.6})
    await add.evaluate(el=>{window.oldWalk=el})
    await add.click(); await score(1,1)
    await check('issue',/1 球待确认/)
    assert(await $('walkList').isHidden())
    await p.evaluate(()=>oldWalk.click()); await check('count',/已记 3 球/)
    await click('undo'); await reveal(1)
    await p.evaluate(()=>oldWalk.click()); await check('count',/已记 2 球/)
    await click('redo'); await check('issue',/1 球待确认/)
    await click('issue'); await step(1,1); await click('A')
    await score(2,1)
    assert.doesNotMatch(await report('after'),/疑似走动/)
    const saved = await save('save','corrected.json')
    const raw=fs.readFileSync(saved,'utf8')
    assert.doesNotMatch(raw,/walk|trace|疑似走动|blob:/)
    await click('reset')
    await $('bookFile').setInputFiles(saved)
    await p.waitForFunction(()=>!document.querySelector('#restore').disabled)
    await $('videoFile').setInputFiles(path.join(dir,'bridge.mp4'))
    await $('fullScan').waitFor({state:'visible'})
    await finish()
    await check('fullResult',/没有新的/)
    assert(await $('walkList').isHidden())
    await score(2,1)
    console.log('PASS raw fallback, guarded scoreboard, ordered scoring, report, correction, stale, undo, reopen')
    await open('walk'); await finish()
    assert(await $('reviewBox').isHidden())
    await reveal(1); await score(0,0)
    await check('count',/已记 0 球/); await check('state',/本机复盘/)
    await p.setViewportSize({width:320,height:750})
    assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
    await p.screenshot({path:path.join(dir,'small.png')})
    await p.setViewportSize({width:1366,height:900})
    await add.evaluate(el=>{window.oldWalk=el})
    await click('moreScan'); await click('selectCourt')
    assert(await $('walkList').evaluate(el=>el.inert))
    await click('cancelCourt')
    await $('fullScan').evaluate(b=>{b.click();b.click()})
    await p.evaluate(()=>oldWalk.click())
    await check('status',/取消/); await check('count',/已记 0 球/)
    await reveal(1)
    await seek(4);await click('mark');await seek(5);await click('A')
    await finish()
    assert(await $('walkList').isHidden())
    await check('fullResult',/没有新的/)
    await score(1,0)
    console.log('PASS walk only, no automatic writes, 320px, cancel, prior manual overlap and no network')
    await open('twice'); await finish(); await reveal(2)
    await add.click(); await reveal(1)
    await check('issue',/1 球待确认/)
    await click('undo'); await reveal(2)
    await click('redo'); await reveal(1)
    await add.click(); await check('issue',/2 球待确认/)
    await score(0,0)
    assert(await $('walkList').isHidden())
    await click('undo'); await reveal(1)
    const pending = await save('save','pending.json')
    await $('bookFile').setInputFiles(pending)
    await $('walkList').waitFor({state:'hidden'})
    await check('issue',/1 球待确认/)
    await finish(); await step(1,1); await click('pending')
    await reveal(1)
    await check('issue',/1 球待确认/)
    await score(0,0)
    console.log('PASS two walks, pending before scanner suggestions, resume and undo')
    assert.deepEqual(errors,[])
  } finally { await browser.close() }
}
run().catch(e=>{console.error(e);process.exitCode=1})

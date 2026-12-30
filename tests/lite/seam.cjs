// TEST-267. Use the real local page and the actual ledger, including saved edits.
'use strict'
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const {pathToFileURL} = require('node:url')
const {chromium} = require('playwright')
const {sample} = require('./seam_fixture.cjs')
const root = path.resolve(__dirname,'../..')
const lab = path.join(root,'.local/267-scan')
fs.mkdirSync(lab,{recursive:true})
const dir = fs.mkdtempSync(path.join(lab,'test-'))
let target = path.join(root,'羽迹简版.html')
if (process.argv[2]) {
  target = path.join(dir,'single.html')
  fs.copyFileSync(path.resolve(process.argv[2]),target,fs.constants.COPYFILE_EXCL)
}
async function run() {
  const browser = await chromium.launch({channel:'msedge', headless:true,
    args:['--disable-background-networking','--disable-sync','--host-resolver-rules=MAP * ~NOTFOUND']})
  try {
    const ctx = await browser.newContext({acceptDownloads:true,serviceWorkers:'block',offline:true})
    const errors = []
    await ctx.route('**/*',route=>{
      if (/^(file|blob|data):/.test(route.request().url())) return route.continue()
      errors.push('network'); return route.abort()
    })
    const page = await ctx.newPage()
    page.on('pageerror',err=>errors.push(err.message))
    page.setDefaultTimeout(25000)
    const $ = id => page.locator('#'+id)
    const rows = page.locator('#clips .clip')
    const go = rows.first().locator('button').first()
    const add = rows.first().locator('.accept')
    const click = id => $(id).click()
    const loaded = () => page.waitForFunction(()=>!document.querySelector('#restore').disabled)
    const open = async (kind, saved) => {
      const file = path.join(dir,kind+'.mp4')
      if (!fs.existsSync(file)) fs.writeFileSync(file,sample(kind),{flag:'wx'})
      await page.goto(pathToFileURL(target).href)
      if (saved) { await $('bookFile').setInputFiles(saved); await loaded() }
      await $('videoFile').setInputFiles(file)
      await page.waitForFunction(()=>!document.querySelector('#scan').disabled)
      await click('moreScan')
    }
    const scan = async id => {
      await click(id)
      await $('clips').waitFor({state:'visible'})
    }
    const seek = async t => {
      await page.locator('video').evaluate((v,t)=>{v.pause(); v.currentTime=t},t)
      await page.waitForFunction(()=>!document.querySelector('video').seeking)
    }
    const download = async (id,name) => {
      const next = page.waitForEvent('download')
      await click(id)
      const file = path.join(dir,name)
      await (await next).saveAs(file)
      return file
    }
    const save = async name => {
      const file = await download('save',name+'.json')
      await click('confirmSave')
      return file
    }
    const score = async () => [await $('home').textContent(),await $('away').textContent()]
    const exercise = async kind => {
      await open(kind)
      await scan('scan')
      const first = await rows.allTextContents()
      await scan('scanNext')
      console.log(kind,first,await rows.allTextContents())
    }
    console.log(path.basename(dir),path.basename(target))
    const twoSides = ['dark-cut','dark-before','dark-after','pause','cut']
    for (const kind of [...twoSides,'flash','left','right']) {
      await exercise(kind)
      assert(!(await $('clips').innerText()).includes('跨段回看'))
      assert.equal(await rows.count(),['left','flash'].includes(kind) ? 0 : 1)
      const prior = $('clips').getByRole('button',{name:/回看上段/})
      const keepPrior = twoSides.includes(kind) || kind==='left'
      assert.equal(await prior.count(),keepPrior ? 1 : 0)
      if (keepPrior) {
        await prior.click()
        await page.waitForFunction(()=>!document.querySelector('video').seeking)
        assert(await page.locator('video').evaluate(v=>v.currentTime<600 && !v.paused))
      }
      if (await rows.count()) {
        await go.click()
        await page.waitForFunction(()=>!document.querySelector('video').seeking)
        assert(await page.locator('video').evaluate(v=>v.currentTime>=600))
      }
      assert.deepEqual(await score(),['0','0'])
    }
    await exercise('dark')
    assert.equal(await rows.count(),1)
    assert.match(await go.innerText(),/跨段回看/)
    await exercise('continuous')
    assert.equal(await rows.count(),1)
    assert.match(await go.innerText(),/跨段回看/)
    await go.click()
    await page.waitForFunction(()=>{
      const v=document.querySelector('video')
      return !v.paused && !v.seeking && v.currentTime>=590 && v.currentTime<596
    })
    await page.screenshot({path:path.join(dir,'joined.png')})
    await $('rate').selectOption('2')
    await page.waitForFunction(()=>{
      const v=document.querySelector('video')
      return !v.paused && v.currentTime>=600 && v.currentTime<606
    })
    await page.waitForFunction(()=>{
      const v=document.querySelector('video')
      return v.paused && !v.seeking && v.currentTime>=606 && v.currentTime<608
    })
    await add.click(); await add.click()
    assert.match(await $('status').innerText(),/重叠/)
    assert.equal(await $('issue').innerText(),'1 球待确认')
    assert.deepEqual(await score(),['0','0'])
    const saved = await save('joined')
    const ops = JSON.parse(fs.readFileSync(saved,'utf8')).book.ops
    assert.equal(ops.length,1)
    const row = ops[0].action.entry
    assert(row.start>=590000 && row.start<=594000 && row.end>=606000 && row.end<608000)
    assert.equal(row.choice,'pending')
    await open('continuous',saved)
    assert.equal(await $('issue').innerText(),'1 球待确认')
    await click('undo'); assert.match(await $('count').innerText(),/^已记 0 球$/)
    await click('redo'); assert.match(await $('count').innerText(),/^已记 1 球$/)
    await save('reopened')
    console.log('PASS joined playback, pending, duplicate, reopen, undo and redo',row.start,row.end)
    await open('continuous')
    await scan('scan')
    await seek(598); await click('A')
    await scan('scanNext')
    assert.match(await go.innerText(),/跨段回看/)
    await add.click()
    assert.match(await $('status').innerText(),/重叠/)
    assert.deepEqual(await score(),['1','0'])
    assert.equal(await $('count').innerText(),'已记 1 球')
    await seek(600); await scan('scanHere')
    assert.doesNotMatch(await go.innerText(),/跨段回看/)
    await go.click()
    await page.waitForFunction(()=>!document.querySelector('video').seeking)
    assert(await page.locator('video').evaluate(v=>v.currentTime>=600))
    await scan('scan')
    await page.evaluate(()=>{
      window.oldButton=document.querySelector('#scanNext')
      oldButton.click();document.querySelector('#scan').click()
    })
    assert(await $('clips').isHidden())
    await seek(600); await scan('scanHere')
    await page.evaluate(()=>oldButton.click())
    assert.doesNotMatch(await go.innerText(),/跨段回看/)
    const report = fs.readFileSync(await download('export','manual.txt'),'utf8')
    assert(report.includes('0:09:58.000') && report.includes('我方得分') && !report.includes('暂记'))
    const manual = JSON.parse(fs.readFileSync(await save('manual'),'utf8')).book.ops
    assert.equal(manual.length,1)
    assert.equal(manual[0].action.entry.choice,'A')
    assert.equal(manual[0].action.entry.end,598000)
    await click('reset')
    await $('videoFile').setInputFiles(path.join(dir,'right.mp4'))
    await page.waitForFunction(()=>!document.querySelector('#scan').disabled)
    await page.evaluate(()=>oldButton.click())
    assert(await $('clips').isHidden())
    assert.deepEqual(errors,[])
    console.log('PASS manual overlap, direct seek, cancel, stale click, reset, no external requests')
  } finally { await browser.close() }
}
run().catch(error=>{console.error(error);process.exitCode=1})

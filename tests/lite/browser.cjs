// TEST-255. Exercise the real page with generated local recordings and no network.
'use strict'
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const {pathToFileURL} = require('node:url')
const {execFileSync} = require('node:child_process')
const {chromium} = require('playwright')
const root = path.resolve(__dirname, '../..')
const lab = path.join(root, '.local/255-work')
fs.mkdirSync(lab, {recursive:true})
const dir = fs.mkdtempSync(path.join(lab, 'test-'))
function make(name, input) {
  const file = path.join(dir, name + '.mp4')
  execFileSync(path.join(root,'out/app/ddadca0cf491/core/media/ffmpeg.exe'), [
    '-v','error','-nostdin','-n','-f','lavfi','-i',input,'-c:v','libx264','-preset','ultrafast',
    '-pix_fmt','yuv420p','-movflags','+faststart',file], {windowsHide:true})
  return file
}
const game = make('game', 'testsrc2=size=480x270:rate=24:duration=16')
const other = make('other','color=c=teal:s=480x270:r=24:d=16')
async function run(){
  const browser = await chromium.launch({channel:'msedge',headless:true,
    args:['--disable-background-networking','--disable-component-update','--disable-sync','--host-resolver-rules=MAP * ~NOTFOUND']})
  try {
    const ctx = await browser.newContext({acceptDownloads:true,serviceWorkers:'block',viewport:{width:1366,height:900}})
    let requests = 0
    const errors = []
    await ctx.route('**/*', route => {
      if (/^(file|blob|data):/.test(route.request().url())) return route.continue()
      requests++
      return route.abort()
    })
    const p = await ctx.newPage()
    p.setDefaultTimeout(8000)
    p.on('pageerror',err=>errors.push(err.message))
    const $ = id => p.locator('#'+id)
    const click = id => $(id).click()
    const msg = async (id, s) => assert.ok((await $(id).innerText()).includes(s),id+' expected '+s+' got '+await $(id).innerText())
    const score = async s => assert.equal(await $('home').innerText()+'-'+await $('away').innerText(),s)
    const set = async (id,file) => {
      await $(id).setInputFiles(file)
      await p.waitForFunction(()=>!document.getElementById('restore').disabled)
    }
    const at = async t => {
      await p.locator('video').evaluate((el,t)=>{el.pause();el.currentTime=t},t)
      await p.waitForFunction(()=>!document.querySelector('video').seeking)
    }
    const download = async (id,name) => {
      const next = p.waitForEvent('download')
      await click(id)
      const file = path.join(dir,name)
      await (await next).saveAs(file)
      return file
    }
    let target=path.join(root,'羽迹简版.html')
    if (process.argv[2]) {
      target = path.join(dir,'standalone.html')
      fs.copyFileSync(path.resolve(process.argv[2]), target, fs.constants.COPYFILE_EXCL)
    }
    console.log(path.basename(dir),path.basename(target))
    await p.goto(pathToFileURL(target).href)
    assert.equal(await $('A').isDisabled(),true)
    await p.screenshot({path:path.join(dir,'empty.png')})
    await set('videoFile',{name:'bad.mp4',mimeType:'video/mp4',buffer:Buffer.from('bad')})
    await msg('status','画面')
    await set('videoFile',game)
    await msg('filename','game.mp4')
    await $('rate').selectOption('1.5')
    assert.equal(await p.locator('video').evaluate(v=>v.playbackRate),1.5)
    await click('scan')
    await p.waitForFunction(()=>!document.getElementById('clips').hidden, null, {timeout:30000})
    await score('0-0')
    await at(1); await click('mark'); await at(3); await click('A')
    await score('1-0')
    await click('B'); await score('1-0')
    await at(6); await click('pending'); await at(8); await click('B'); await score('1-1')
    await msg('issue','1 球'); await msg('metrics','50%')
    await p.locator('#rows select').nth(1).selectOption('B')
    await score('1-2'); await msg('insight','连续丢掉 2 分')
    await click('undo'); await score('1-1'); await click('redo'); await score('1-2')
    await p.screenshot({path:path.join(dir,'match.png'),fullPage:true})
    await click('highlight')
    await p.waitForFunction(()=>{const v=document.querySelector('video');return !v.paused && v.currentTime>=6 && v.currentTime<8})
    await p.waitForFunction(()=>document.querySelector('video').paused)
    await at(10); await click('pending')
    p.once('dialog',dialog=>dialog.dismiss())
    await click('reset'); await msg('count','4 球')
    const report = fs.readFileSync(await download('export','report.txt'),'utf8')
    assert(report.includes('连续丢掉 2 分') && report.includes('我方 1 ∶ 2 对方') && !report.includes('game.mp4'))
    await p.evaluate(() => {
      const click = HTMLAnchorElement.prototype.click
      HTMLAnchorElement.prototype.click = function () { HTMLAnchorElement.prototype.click = click }
    })
    await click('save')
    await msg('status','下载')
    p.once('dialog', dialog => dialog.dismiss())
    await click('reset')
    await msg('count','4 球')
    const work = await download('save','saved.json')
    await click('confirmSave')
    const data = fs.readFileSync(work,'utf8')
    assert(!data.includes('game.mp4') && !data.includes(dir))
    console.log('playback, scan, score, duplicate, correction, undo/redo, replay, report, save OK')
    await p.reload()
    await set('bookFile',work); await score('1-2')
    await set('videoFile',other); await msg('status','不匹配'); await score('1-2')
    assert.equal(await p.locator('video').count(),0)
    await set('videoFile',game)
    await msg('status','定位')
    await set('bookFile',{name:'changed.json',mimeType:'application/json',buffer:Buffer.from(data.replace('"choice":"A"','"choice":"B"'))})
    await msg('status','校验失败'); await score('1-2')
    await p.locator('#rows select').first().selectOption('replay'); await score('1-2')
    await msg('count','3 球')
    for(const width of [1366,810,375,320]){
      await p.setViewportSize({width,height:800})
      assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true,'overflow '+width)
    }
    assert.equal(requests,0);assert.deepEqual(errors,[])
    console.log('restore, wrong video, bad draft, ignore, layout, zero external requests PASS')
  } finally {await browser.close()}
}
run().catch(e=>{console.error(e);process.exitCode=1})

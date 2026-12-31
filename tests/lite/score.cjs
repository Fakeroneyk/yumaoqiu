// TEST-263. Feed real encoded files through the same input as the user.
'use strict'
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const {pathToFileURL} = require('node:url')
const {chromium} = require('playwright')
const makeScore = require('./score_fixture.cjs')

async function run() {
  const root = path.resolve(__dirname, '../..')
  const lab = path.join(root, '.local/263-score')
  fs.mkdirSync(lab, {recursive:true})
  const dir = fs.mkdtempSync(path.join(lab,'run-'))
  console.log(path.basename(dir))
  const pageFile = process.argv[2] ? path.join(dir,'portable.html') : path.join(root,'羽迹简版.html')
  if (process.argv[2]) fs.copyFileSync(process.argv[2],pageFile,fs.constants.COPYFILE_EXCL)
  const browser = await chromium.launch({channel:'msedge',headless:true,
    args:['--disable-background-networking','--disable-component-update','--disable-sync','--host-resolver-rules=MAP * ~NOTFOUND']})
  try {
    const p = await browser.newPage({offline:true,serviceWorkers:'block',acceptDownloads:true,viewport:{width:1280,height:900}})
    p.setDefaultTimeout(10000)
    const errors = []
    p.on('pageerror',e=>errors.push(e.message))
    p.on('request',r=>{if (!/^(blob|file|data):/.test(r.url())) errors.push('external')})
    const $ = id => p.locator('#'+id)
    const click = id => $(id).click()
    const ready = () => p.waitForFunction(()=>{
      const v=document.querySelector('video')
      return v && !v.seeking && v.readyState>=2 && !document.getElementById('A').disabled
    })
    const seek = async t => {
      await p.locator('video').evaluate((v,t)=>{v.pause();v.currentTime=t}, t)
      await ready()
    }
    const pending = async (a,b) => {
      await seek(a); await click('mark'); await seek(b); await click('pending')
    }
    const start = async () => {
      await click('issue'); await ready()
      await p.locator('video').evaluate(v=>v.pause())
    }
    const panel = async (side='Left') => {
      await click('selectBoard')
      const controls=['A','B','mark','pending','back','forward','rate','reviewAgain']
      assert(await p.evaluate(keys=>keys.every(k=>document.getElementById(k).disabled) &&
        document.querySelector('video').inert,controls),'freeze player and scoring while selecting')
      const b = await $('boardCanvas').boundingBox()
      const scale = Math.min(b.width/640,b.height/360)
      const x = b.x + (b.width-640*scale)/2, y = b.y+(b.height-360*scale)/2
      await p.mouse.move(x+34*scale,y+26*scale)
      await p.mouse.down()
      await p.mouse.move(x+190*scale,y+86*scale,{steps:4})
      await p.mouse.up()
      await click('board'+side)
    }
    const hint = async text => {
      await p.waitForFunction(()=>document.getElementById('boardHint').dataset.state==='ready')
      const result=await $('boardHint').innerText()
      assert(result.includes(text),result)
      console.log(result)
    }
    const choices = () => p.locator('#rows select').evaluateAll(all=>all.map(e=>e.value))
    const game=await makeScore(dir,'game')
    await p.goto(pathToFileURL(pageFile).href)
    await $('videoFile').setInputFiles(game); await ready()
    await pending(.5,3); await pending(5.5,8)
    await start()
    await click('selectBoard')
    await p.evaluate(()=>['forward','reviewAgain','A','pending'].forEach(k=>document.getElementById(k).click()))
    assert.deepEqual(await choices(),['pending','pending'])
    assert(await $('boardCanvas').isVisible())
    await click('selectBoard')
    assert(await $('boardCanvas').isHidden())
    assert(await p.locator('video').evaluate(v=>!v.inert))
    await ready(); await panel()
    await hint('建议我方')
    assert.deepEqual(await choices(),['pending','pending'])
    assert.equal(await $('home').innerText(),'0')
    await p.screenshot({path:path.join(dir,'score.png'),fullPage:true})
    await click('boardAfter')
    await p.waitForFunction(()=>{const v=document.querySelector('video');return !v.seeking && v.paused && v.currentTime>3.5})
    await click('reviewAgain'); await ready()
    await click('pending'); await hint('上一球')
    await click('exitReview'); await ready()
    await start()
    assert(await $('clearBoard').isHidden())
    await panel('Right'); await hint('建议对方')
    await click('clearBoard')
    assert.equal(await $('boardHint').textContent(),'')
    await panel(); await hint('建议我方')
    await click('A'); await ready(); await hint('建议对方')
    assert.deepEqual(await choices(),['pending','A'])
    await click('B'); await ready()
    assert.deepEqual(await choices(),['B','A'])
    await click('undo'); await ready()
    await p.locator('#rows select').last().selectOption('B')
    await start(); await panel(); await hint('已记比分')
    assert.deepEqual(await choices(),['pending','B'])
    await click('exitReview'); await ready()
    const save=p.waitForEvent('download')
    await click('save')
    const file=path.join(dir,'saved.json')
    await (await save).saveAs(file)
    await click('confirmSave')
    await p.reload()
    await $('bookFile').setInputFiles(file)
    await p.waitForFunction(()=>document.querySelectorAll('#rows select').length===2)
    await $('videoFile').setInputFiles(game); await ready()
    assert.deepEqual(await choices(),['pending','B'])
    await start(); assert(await $('clearBoard').isHidden())
    await panel(); await click('exitReview'); await ready()
    assert.equal(await $('boardHint').textContent(),'')
    await click('reset')
    console.log('PASS evidence, skip, mapping, original decisions, reopen and stale results')
    for (const kind of ['jump','flash','blank','cut','near','tail']) {
      await $('videoFile').setInputFiles(['near','tail'].includes(kind)?game:await makeScore(dir,kind))
      await ready()
      await pending(...(kind==='tail'?[9,11.9]:[.5,3]))
      if(kind==='near') await pending(3.2,6)
      await start(); await panel()
      await hint('请手动核对')
      assert(!(await $('boardHint').innerText()).includes('建议'))
      assert((await choices()).every(c=>c==='pending'))
      await click('exitReview'); await ready()
      p.once('dialog',dialog=>dialog.accept())
      await click('reset')
    }
    // TEST-309. A temporary change can cover all three original tail probes.
    // A different score or a masked board can also fall between probes.
    for (const [kind,a,b,following] of [
      ['flash',.5,2.47],['lateFlash',.5,3,5.5],['conflict',.5,3],['obscured',.5,3],
      ['game',.5,2,3.5],['game',.5,2,4.4],['game',.5,2,3.079]
    ]) {
      await $('videoFile').setInputFiles(kind==='game'?game:makeScore(dir,kind)); await ready()
      await pending(a,b)
      if (following) await pending(following,6)
      await start(); await panel(); await hint('请手动核对')
      const text=await $('boardHint').innerText()
      assert.doesNotMatch(text,/建议|读取中断/)
      assert.match(text,kind==='obscured'?/不清/:following===3.079?/画面不足/:/不稳定/)
      assert.equal(await $('boardAfter').count(),0)
      assert((await choices()).every(c=>c==='pending'))
      await click('exitReview'); await ready()
      p.once('dialog',d=>d.accept())
      await click('reset')
    }
    console.log('PASS two flashes, conflicting and obscured scores, next rally and insufficient hold')

    for (const [kind,a,b,side,after] of [
      ['single',0,16,'Left',18.8],['nearEnd',.5,6.5,'Right',9.3],['game',.5,2,'Left',4.8]
    ]) {
      await $('videoFile').setInputFiles(kind==='game'?game:makeScore(dir,kind)); await ready()
      await pending(a,b); await start(); await panel(side)
      await hint(side==='Left'?'建议我方':'建议对方')
      assert.equal(await p.locator('.boardProof canvas').count(),2)
      const old=await $('boardAfter').elementHandle()
      for(const [button,ms] of [['boardBefore',a*1000+80],['boardAfter',after*1000]]){
        await click(button)
        await p.waitForFunction(t=>{
          const v=document.querySelector('video')
          return v.paused && !v.seeking && Math.round(v.currentTime*1000)===t
        },ms)
        assert.deepEqual(await choices(),['pending'])
        assert.equal(await $('home').innerText(),'0')
        assert.equal(await $('away').innerText(),'0')
      }
      if(kind==='game'){
        // The delayed proof is outside the rally. Return to it before scoring.
        await click('B')
        assert.match(await $('status').innerText(),/已离开这球/)
        assert.deepEqual(await choices(),['pending'])
        await click('reviewAgain'); await ready()
        await click('B'); await ready()
        await p.waitForFunction(()=>document.querySelector('#reviewBox').hidden)
        const save=p.waitForEvent('download')
        await click('save')
        const opposite=path.join(dir,'opposite.json')
        await (await save).saveAs(opposite)
        await click('confirmSave')
        await seek(1); await old.evaluate(b=>b.onclick())
        assert.equal(await p.locator('video').evaluate(v=>v.currentTime),1)
        await p.reload()
        await $('bookFile').setInputFiles(opposite)
        await p.waitForFunction(()=>document.querySelectorAll('#rows select').length===1)
        await $('videoFile').setInputFiles(game); await ready()
        assert.deepEqual(await choices(),['B'])
        assert.equal(await $('away').innerText(),'1')
        const report=p.waitForEvent('download')
        await click('export')
        const file=path.join(dir,'opposite.txt')
        await (await report).saveAs(file)
        assert.match(fs.readFileSync(file,'utf8'),/我方 0 ∶ 1 对方/)
      }else{
        await click('exitReview'); await ready()
        p.once('dialog',d=>d.accept())
      }
      await click('reset')
    }
    console.log('PASS early, near-end and delayed update, tap both proofs, opposite manual decision and report')
    await p.setViewportSize({width:320,height:780})
    await $('videoFile').setInputFiles(game); await ready()
    await pending(.5,3); await start(); await panel(); await hint('建议我方')
    assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
    await p.locator('video').evaluate(v=>v.dispatchEvent(new Event('error')))
    assert(await $('reviewBox').isHidden())
    assert.equal(await $('boardHint').textContent(),'')
    assert.deepEqual(errors,[])
    console.log('PASS jump, flash, blank, cut, next row, tail, layout, playback error and offline')
  } finally { await browser.close() }
}
run().catch(e=>{console.error(e);process.exitCode=1})

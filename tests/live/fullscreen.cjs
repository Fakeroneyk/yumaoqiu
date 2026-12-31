// TEST-343. Native Edge fullscreen, controls and rendered frames. Only the
// poses of the in-memory 640x360 fixture are supplied by the test.
'use strict'
const assert=require('node:assert/strict')
const path=require('node:path')
const {pathToFileURL}=require('node:url')
const {chromium}=require('playwright')
const {movie,control,inspect}=require('./compare.cjs')
const people=require('./correct.cjs')

async function run() {
  assert.equal(process.argv.length,3,'node tests/live/fullscreen.cjs PAGE')
  const url=pathToFileURL(path.resolve(process.argv[2])).href,clip=movie()
  const browser=await chromium.launch({channel:'msedge',headless:true,
    args:['--disable-background-networking','--disable-sync','--host-resolver-rules=MAP * ~NOTFOUND']})
  try {
    const page=await browser.newPage({offline:true,serviceWorkers:'block',acceptDownloads:false,
      viewport:{width:1366,height:900}})
    const errors=[]
    await page.route('**/*',route=>{
      const u=route.request().url()
      if(u===url || /^(blob|data):/.test(u)) return route.continue()
      errors.push('unexpected request '+new URL(u).protocol)
      return route.abort()
    })
    page.on('pageerror',e=>errors.push(e.message))
    page.on('websocket',()=>errors.push('unexpected websocket'))
    const spec=JSON.stringify({name:clip.name,size:clip.buffer.length})
    await page.addInitScript({content:'('+control+')('+spec+','+people+')'})
    await page.goto(url)
    const $=id=>page.locator('#'+id),arm=['90°','—','—'],empty=['—','—','—']
    const settle=()=>page.evaluate(()=>new Promise(ok=>requestAnimationFrame(()=>requestAnimationFrame(()=>ok()))))
    async function full(on) {
      await $('full').click()
      await page.waitForFunction(on=>on?document.fullscreenElement===document.getElementById('deck'):
        !document.fullscreenElement,on)
      await settle()
      assert.equal(await $('fullBar').isVisible(),on)
    }
    async function layout(width) {
      assert(await page.evaluate(width=>{
        const el=id=>document.getElementById(id),rect=id=>el(id).getBoundingClientRect()
        return innerWidth===width && rect('stage').height>0 && rect('stage').bottom<=rect('fullBar').top+1 &&
          el('fullBar').scrollWidth<=el('fullBar').clientWidth+1 &&
          ['fullToggle','fullBones','fullTrail','fullSpeed','fullAnalysis','fullReadings',
            'fullSide','fullRelease','fullElbow','fullKnee','fullSpread','seek','play','full'].every(id=>{
            const r=rect(id)
            return r.width>0 && r.left>=-1 && r.right<=innerWidth+1 && r.top>=-1 && r.bottom<=innerHeight+1
          })
      },width),'fullscreen controls at '+width)
    }
    async function readings(expected,mode=/实时|暂停/,side='right') {
      const current=await page.evaluate(()=>{
        const $=id=>document.getElementById(id)
        return {full:['fullElbow','fullKnee','fullSpread'].map(k=>$(k).textContent),
          original:[...$('metrics').querySelectorAll('b')].map(b=>b.textContent),
          mode:$('fullSource').textContent,side:$('fullSide').value,disabled:$('fullSide').disabled}
      })
      assert.deepEqual(current.full,expected)
      assert.deepEqual(current.original,expected)
      if(mode) assert.match(current.mode,mode)
      assert.equal(current.side,side)
      if(current.mode.includes('回看')) assert(current.disabled)
    }
    async function layer(name,on) {
      const button=$('full'+name)
      await button.click()
      assert.equal(await button.getAttribute('aria-pressed'),String(on))
      assert.equal(await $(name.toLowerCase()).isChecked(),on)
    }
    async function toggle(open) {
      await $('fullToggle').press('Enter')
      await settle()
      assert.equal(await $('fullToggle').getAttribute('aria-expanded'),String(open))
      assert.equal(await $('fullReadings').isVisible(),open)
    }
    async function point(x,y) {
      const r=await $('overlay').boundingBox(),s=Math.min(r.width/640,r.height/360)
      return [r.x+r.width/2+(x-320)*s,r.y+r.height/2+(y-180)*s]
    }
    await $('file').setInputFiles(clip)
    await page.waitForFunction(()=>document.getElementById('playerCount').textContent==='2',null,{timeout:60000})
    assert(await $('fullBar').isHidden())
    await $('rate').selectOption('0.5')
    await full(true)
    await page.mouse.click(...await point(185,150))
    await readings(arm)
    await layout(1366)
    await layer('Bones',false)
    assert(!(await page.evaluate(inspect)).bones.some(Boolean))
    await readings(arm)
    await layer('Bones',true)
    assert((await page.evaluate(inspect)).bones[0])
    await page.mouse.click(...await point(455,150))
    await readings(['—','180°','40 像素'])
    await $('fullSide').selectOption('left')
    assert.equal(await $('side').inputValue(),'left')
    await readings(['—','—','40 像素'],/实时|暂停/,'left')
    await $('fullSide').selectOption('right')
    await $('fullRelease').click()
    await readings(empty,null)
    assert(await $('badge').isHidden())
    await toggle(false)
    await page.mouse.move(...await point(110,40))
    await page.mouse.down()
    await page.mouse.move(...await point(260,315),{steps:5})
    assert(await $('selectionBox').isVisible())
    await page.mouse.up()
    assert(await $('badge').isVisible() && await $('fullReadings').isHidden())
    await toggle(true)
    await readings(arm)
    await layer('Trail',false)
    await layer('Speed',false)
    await full(false)
    assert(!await $('trail').isChecked() && !await $('speed').isChecked())
    await $('speed').check()
    await $('markFrame').click()
    const manual=page.locator('#events>div[data-manual]'),auto=page.locator('#events>div:not([data-manual])')
    assert.equal(await manual.count(),1)
    console.log('PASS native fullscreen, same-frame selection, hand, release, layers and collapsed drag')

    await page.setViewportSize({width:390,height:844})
    await full(true)
    await layout(390)
    assert.equal(await $('fullSpeed').getAttribute('aria-pressed'),'true')
    await layer('Trail',true)
    await toggle(false)
    await $('play').click()
    await page.waitForFunction(()=>!document.getElementById('video').paused && document.getElementById('video').currentTime>.1)
    await toggle(true)
    await page.waitForFunction(()=>document.getElementById('fullSource').textContent.includes('实时') &&
      document.getElementById('fullElbow').textContent!=='—',null,{timeout:4000})
    await auto.waitFor({state:'attached',timeout:6000})
    await $('play').click()
    await full(false)
    await $('side').selectOption('left')
    await manual.locator('button').first().click()
    await page.waitForFunction(()=>document.getElementById('replayHud').textContent.includes('手动定格') &&
      document.querySelector('#metrics b').textContent==='90°')
    await full(true)
    await readings(arm,/回看/)
    const marked=await page.evaluate(inspect)
    assert(marked.frame===0 && marked.bones[0] && !marked.live)
    await $('fullRelease').click()
    assert(await $('replayHud').isHidden())
    await readings(empty,null,'left')
    await full(false)
    assert.equal(await $('side').inputValue(),'left')
    await page.setViewportSize({width:844,height:390})
    await auto.getByRole('button',{name:/^慢放/}).click()
    await page.waitForFunction(()=>!document.getElementById('video').paused &&
      document.getElementById('replayHud').textContent.startsWith('慢放'))
    await full(true)
    await page.waitForFunction(()=>document.getElementById('fullElbow').textContent==='117°' &&
      document.getElementById('fullSource').textContent.includes('回看'),null,{timeout:3500})
    await page.waitForFunction(()=>document.getElementById('video').paused &&
      document.getElementById('compareEnd').getAttribute('aria-pressed')==='true')
    await readings(['68°','—','—'],/回看/)
    assert((await page.evaluate(inspect)).bones[1])
    await layout(844)
    await layer('Analysis',false)
    assert(await $('replayHud').isHidden())
    await layer('Analysis',true)
    await readings(empty,null,'left')
    await full(false)
    assert.equal(await manual.count()+await auto.count(),2)
    assert.deepEqual(errors,[])
    console.log('PASS 390px and landscape, live playback, frozen and slow history, hand isolation and exit')
  } finally {await browser.close()}
}
run().catch(e=>{console.error(e);process.exitCode=1})

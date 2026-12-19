'use strict'
// 109B3b UI state tests. Isolated renderer with a synthetic WebView message transport.
// No media, archive or native host is opened by this test.
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const crypto = require('node:crypto')
const root = path.resolve(__dirname,'../../..')
const runtime = path.join(require('node:os').homedir(),'.cache/codex-runtimes/codex-primary-runtime/dependencies/node')
const meta = require.resolve('playwright/package.json',{paths:[root,runtime]})
const { chromium } = require(path.dirname(meta))
const hash = data=>crypto.createHash('sha256').update(data).digest('hex')
const origin = 'https://studio.invalid/'
const resources = new Map([['index.html','text/html'],['app.css','text/css'],['app.js','text/javascript']])
const report = {passed:false, synthetic:true, checks:[], errors:[], layouts:[], shots:{}, documents:0}
const area = path.join(root,'.local','124-ui')
const write = (name,data)=>fs.writeFileSync(path.join(folder,name),data,{flag:'wx'})
const blank = {session:'',opponent:'',goal:''}
const labels = {session:'周六晚双打',opponent:'小周 / 小林',goal:'接杀后回中'}
const digest = n=>n.toString(16).padStart(64,'0')
const row = n=>({name:'周六场地 8 & 9.mp4',mode:n%2?'managed':'reference',fingerprint:digest(n),size:4096})
const rich = r=>({...r,version:7,labels,prior:blank})
const rows = [row(1),row(2)]
const details = {codec:'hevc',width:1920,height:1080,rotation:'90',frames:300,stream:1,durationMs:9999}
let folder

function inputs() {
  const capture = {script:hash(fs.readFileSync(__filename))}
  for(const key of resources.keys()) capture[key]=hash(fs.readFileSync(path.join(root,'src/ui',key)))
  return capture
}

async function exercise(page) {
  const pass = name=>report.checks.push(name)
  const send = data=>page.evaluate(data=>window.chrome.webview.dispatchEvent(new MessageEvent('message',{data})),data)
  const commands = ()=>page.evaluate(()=>window.sent)
  const latest = async expected=>assert.equal((await commands()).at(-1),expected)

  const press = key=>page.keyboard.press(key)
  const click = id=>page.locator('#'+id).click()
  const field = id=>page.locator('#'+id)
  const text = id=>field(id).textContent()
  const once = id=>field(id).evaluate(el=>{el.click();el.click()})
  const state = async value=>assert.equal(await field('samplePanel').getAttribute('data-state'),value)
  const sample = (seq,state,data={})=>send({type:'sample',seq,state,...data})
  const ready = (seq=3,extra={})=>sample(seq,'ready',{stream:1,startTicks:'60000',stopTicks:'660000',
    firstPts:'-700',frames:300,url:origin+'sample/'+'b'.repeat(32)+'.mp4',...extra})
  const present = sec=>page.evaluate(time=>window.present(time),sec)
  const frame = (serial,ticks,pts,seq=3)=>sample(seq,'frame',{serial,ticks,pts,stream:1})
  const active = '#recordings li:first-child .inspectButton'
  const begin = async(readOnly=false,extra={})=>{
    await page.goto(origin)
    await send({id:'first',ok:true,rev:8,result:{archive:'1'.repeat(32),recordings:2,readOnly}})
    await send({type:'privacy',enabled:true,generation:1,canRelax:true,pending:false,saved:true,notice:'ready'})
    await send({type:'library',rows,offset:0,recordings:2,rev:8})
    await page.locator(active).click()
    await latest('library.find:1:0:::')
    await send({type:'catalog',state:'found',seq:1,offset:0,recordings:2,matched:2,rows:rows.map(rich),rev:8})
    await latest('library.inspect:2:1:0')
    assert.ok(!await field('samplePanel').isVisible())
    await send({type:'source',seq:2,state:'inspected',rev:8,recordings:2,fingerprint:digest(1),
      mode:'managed',...details,frames:900,durationMs:30000,...extra})
    assert.ok(await field('samplePanel').isVisible())
    await state('idle')
  }
  const start = async()=>{
    await field('sampleStart').fill('1.010')
    await once('sampleOpen')
    await latest('library.sample:3:2:1010')
    await sample(3,'preparing')
    await state('preparing')
  }
  const video = async()=>{
    await start()
    await ready()
    await present(0)
    await latest('library.frame:3:1:0')
    await frame(1,0,'-700')
    await state('ready')
    assert.equal(await text('samplePts'),'-700')
    assert.equal(await field('samplePts').getAttribute('data-stream'),'1')
    assert.match(await text('sampleInterval'),/00:00:01\.000.*00:00:11\.000/)
    assert.ok(!await field('samplePlay').isDisabled())
  }
  const clear = async()=>{
    assert.equal(await field('sampleVideo').count(),0)
    assert.equal(await text('samplePts'),'')
    assert.equal(await text('sampleInterval'),'')
    assert.equal(await field('samplePts').getAttribute('data-stream'),null)
    assert.equal(await field('samplePts').getAttribute('data-ticks'),null)
    assert.equal(await page.evaluate(()=>window.players.every(el=>el.paused && !el.src && el.flushed)),true)
  }
  const layout = async kind=>{
    for(const [width,height] of [[1280,800],[932,702],[841,600],[721,630],[560,600],[390,650],[320,400]]){
      await page.setViewportSize({width,height})
      const file=kind+'-'+width+'.png'
      const bytes=await page.screenshot()
      write(file,bytes)
      report.shots[file]=hash(bytes)
      const result=await page.evaluate(()=>{
        const box=document.querySelector('#sourceDialog')
        const elements=[...box.querySelectorAll('#samplePanel :is(button,input,p,output,video,span),.panel-body,.panel-actions,#samplePanel')]
        const errors=[]
        for(const el of elements.filter(el=>el.getClientRects().length)){
          el.scrollIntoView({block:'nearest'})
          const r=el.getBoundingClientRect()
          const key=el.id||el.className
          if(r.left<0 || r.right>innerWidth+.5 || el.clientWidth && !el.matches('input') && el.scrollWidth>el.clientWidth+1)
            errors.push([key,'width'])
          if(el.matches('input,button,video') && !el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)))
            errors.push([key,'hit'])
        }
        return {width:innerWidth,overflow:document.documentElement.scrollWidth>innerWidth,errors}
      })
      report.layouts.push({kind,...result})
      assert.deepEqual(result,{width,overflow:false,errors:[]})
    }
    await page.setViewportSize({width:1280,height:800})
  }

  report.phase='controls'
  await begin()
  await layout('start')
  await press('Tab')
  assert.equal(await page.evaluate(()=>document.activeElement.id),'sampleStart')
  for(const invalid of ['','1e3','-1','+1','1.0001','30.001','1:99','09.12a','1..2','NaN']){
    await field('sampleStart').fill(invalid)
    await press('Enter')
    await latest('library.inspect:2:1:0')
    assert.equal(await field('sampleStart').getAttribute('aria-invalid'),'true')
  }
  await start()
  await click('sampleClose')
  await latest('library.release:3')
  await ready()
  await state('closing')
  await clear()
  await sample(3,'closed')
  await state('idle')
  await click('sampleEnd')
  await latest('library.sample:4:2:end')
  await sample(3,'failed',{hint:'changed'})
  await ready(4,{frames:1,startTicks:'1799981',stopTicks:'1800000',firstPts:'9007199254740992'})
  await present(0)
  await latest('library.frame:4:1:0')
  await frame(1,0,'9007199254740992',4)
  assert.equal(await text('samplePts'),'9007199254740992')
  assert.match(await text('sampleInterval'),/不足|短|末帧/)
  await press('Escape')
  assert.deepEqual((await commands()).slice(-2),['library.release:4','library.dismiss:2'])
  await clear()
  assert.ok(await page.locator(active).evaluate(el=>document.activeElement===el))
  pass('input-cancel-late-ready-end-escape')

  report.phase='read-only'
  await begin(true)
  await video()
  await layout('paused')
  await click('samplePlay')
  assert.equal(await page.evaluate(()=>window.players[0].paused),false)
  await present(.1)
  assert.equal(await text('samplePts'),'')
  await present(.2)
  await present(.3)
  await click('samplePlay')
  assert.equal(await page.evaluate(()=>window.players[0].paused),true)
  const frameCommand=(await commands()).at(-1)
  assert.match(frameCommand,/^library\.frame:3:[0-9]+:36000$/)
  await frame(Number(frameCommand.split(':')[2]),36000,'17300')
  assert.equal(await text('samplePts'),'17300')
  await click('sampleClose')
  await clear()
  await sample(3,'closed')
  await state('idle')
  await field('sampleStart').fill('1')
  await click('sampleOpen')
  await latest('library.sample:4:2:1000')
  await ready(4)
  await page.evaluate(()=>window.stale())
  await present(0)
  await latest('library.frame:4:1:0')
  await frame(1,0,'-700',4)
  await sample(3,'closed')
  await sample(3,'failed',{hint:'expired'})
  await state('ready')
  await sample(4,'failed',{hint:'stale'})
  await clear()
  await state('failed')
  assert.match(await text('sampleStatus'),/刷新/)
  assert.equal(await text('inspectDuration'),'00:00:30.000')
  await once('sampleOpen')
  await latest('library.frame:4:1:0')
  await click('sourceBack')
  await latest('library.dismiss:2')
  pass('read-only-clear-buffer-and-ignore-old-events')

  report.phase='seek'
  await begin()
  await video()
  const seek = ticks=>field('sampleSeek').evaluate((s,n)=>{
    s.value=String(n)
    s.dispatchEvent(new Event('input'))
    s.dispatchEvent(new Event('change'))
  },ticks)
  await seek(180000)
  await page.evaluate(()=>window.seekDone())
  assert.equal(await text('samplePts'),'')
  await present(1.5)
  await latest('library.frame:3:2:180000')
  await seek(599999)
  await page.evaluate(()=>window.seekDone())
  await present(4.96666667)
  await latest('library.frame:3:3:596000')
  await frame(2,180000,'89300')
  assert.equal(await text('samplePts'),'')
  await frame(3,596000,'297300')
  assert.equal(await text('samplePts'),'297300')
  assert.equal(await field('samplePts').getAttribute('data-ticks'),'596000')
  await sample(3,'failed',{hint:'expired'})
  await clear()
  assert.match(await text('sampleStatus'),/过期/)
  await once('sampleOpen')
  await latest('library.sample:4:2:1010')
  pass('seek-shown-frame-not-clock-late-reply-retry')

  report.phase='held'
  await begin(false,{durationMs:16000,frames:2})
  await field('sampleStart').fill('10.5')
  await click('sampleOpen')
  await latest('library.sample:3:2:10500')
  await ready(3,{frames:1,startTicks:'0',stopTicks:'600000'})
  await present(0)
  await frame(1,0,'-700')
  await state('ready')
  await field('sampleSeek').focus()
  await press('Home')
  assert.equal(await text('samplePts'),'-700')
  assert.equal(await field('sampleVideo').evaluate(v=>v.seeking),false)
  await press('ArrowRight')
  await present(.25)
  await page.evaluate(()=>window.seekDone())
  await latest('library.frame:3:1:0')
  assert.equal(await text('samplePts'),'')
  await page.evaluate(()=>Object.defineProperty(window.players[0],'ended',{value:true}))
  await present(0)
  await latest('library.frame:3:2:0')
  await frame(2,0,'-700')
  await field('sampleVideo').evaluate(v=>v.dispatchEvent(new Event('ended')))
  assert.equal(await text('samplePts'),'-700')
  assert.equal(await field('sampleSeek').inputValue(),'12000')
  assert.match(await text('sampleStatus'),/已暂停/)
  pass('long-held-first-home-and-paused-final-frame')

  report.phase='playback-error'
  await begin()
  await video()
  await field('sampleVideo').evaluate(v=>v.dispatchEvent(new Event('error')))
  await latest('library.release:3')
  await clear()
  await sample(3,'closed')
  await state('failed')
  assert.match(await text('sampleStatus'),/解码|播放/)
  await layout('error')
  await click('sampleOpen')
  await latest('library.sample:4:2:1010')
  await sample(4,'failed',{hint:'tool'})
  await state('failed')
  await clear()
  pass('playback-error-and-tool-failure')

  report.phase='bad-ready'
  for(const fields of [{stream:2},{frames:0},{frames:901},{stream:'1'},{startTicks:'-1'},
    {startTicks:'060000'},{startTicks:'60000.0'},{stopTicks:'660001'},{stopTicks:'60000'},
    {firstPts:'-0'},{firstPts:'9223372036854775808'},{firstPts:'-9223372036854775808'},
    {startTicks:'60900',stopTicks:'660900'},{other:3},
    ...['','file:///ignored','https://other.invalid/sample/','https://studio.invalid.invalid/sample/ab.mp4',
       '/sample/'+ 'a'.repeat(32)+'.mp4',origin+'sample/'+'a'.repeat(32)+'.mp4?foo=1',
       origin+'sample/'+'a'.repeat(32)+'.mp4#fragment',origin+'sample/'+'A'.repeat(32)+'.mp4'].map(url=>({url}))]){
    await begin()
    await start()
    await ready(3,fields)
    await latest('library.release:3')
    await clear()
    await sample(3,'closed')
    await state('failed')
  }
  pass('ready-strict-identity-time-origin-and-resource')
  report.phase='bad-frame'
  for(const fields of [{ticks:1},{pts:'-699'},{pts:3},{pts:'-0700'},{stream:0},{serial:2},{extra:'ignored'}]){
    await begin()
    await start()
    await ready()
    await present(0)
    await sample(3,'frame',{serial:1,ticks:0,pts:'-700',stream:1,...fields})
    await latest('library.release:3')
    await clear()
    await sample(3,'closed')
    await state('failed')
  }
  pass('frame-strict-stream-serial-ticks-and-pts')
  report.phase='pagehide'
  await begin()
  await video()
  await page.evaluate(()=>window.dispatchEvent(new Event('pagehide')))
  await clear()
  assert.deepEqual((await commands()).slice(-2),['library.release:3','library.dismiss:2'])
  pass('leaving-document-removes-playing-source')

  report.phase='sparse-keys'
  await begin()
  await start()
  await ready(3,{frames:3})
  await present(0)
  await frame(1,0,'-700')
  await field('sampleSeek').focus()
  await press('ArrowRight')
  await page.evaluate(()=>window.seekDone())
  await present(0)
  await frame(2,0,'-700')
  await press('ArrowRight')
  assert.equal(await field('sampleSeek').inputValue(),'24000')
  pass('seek-twice-on-held-frame')

  report.phase='keyboard'
  await begin()
  await video()
  await field('sampleSeek').focus()
  await press('ArrowRight')
  assert.equal(await field('sampleSeek').inputValue(),'12000')
  await page.evaluate(()=>window.seekDone())
  await present(.1)
  await latest('library.frame:3:2:12000')
  await frame(2,12000,'5300')
  await press('End')
  assert.equal(await field('sampleSeek').inputValue(),'1200000')
  await page.evaluate(()=>window.seekDone())
  await present(9.9666667)
  await latest('library.frame:3:3:1196000')
  await frame(3,1196000,'597300')
  assert.equal(await text('samplePts'),'597300')
  await page.evaluate(()=>{
    Object.defineProperty(document,'hidden',{value:true,configurable:true})
    document.dispatchEvent(new Event('visibilitychange'))
  })
  await latest('library.release:3')
  await clear()
  await sample(3,'closed')
  await state('idle')
  pass('keyboard-arrows-end-and-hidden-release')

  report.phase='timeout'
  await page.clock.install()
  await begin()
  await start()
  await ready()
  await page.clock.fastForward(20500)
  await latest('library.release:3')
  await clear()
  await sample(3,'closed')
  await state('failed')
  assert.match(await text('sampleStatus'),/超时/)
  await click('sampleOpen')
  await latest('library.sample:4:2:1010')
  await ready(4)
  await present(0)
  await frame(1,0,'-700',4)
  await state('ready')
  await click('sourceBack')
  await clear()
  await frame(2,0,'-700',4)
  assert.deepEqual((await commands()).slice(-2),['library.release:4','library.dismiss:2'])
  pass('callback-timeout-no-black-screen-pass-retry')
}

async function run() {
  assert.equal(process.argv.length,2)
  fs.mkdirSync(area,{recursive:true})
  assert.equal(fs.realpathSync.native(area),area)
  folder=fs.mkdtempSync(path.join(area,'run-'))
  console.log(path.basename(folder))
  const temp=path.join(folder,'temp')
  fs.mkdirSync(temp)
  for (const key of ['TMP','TEMP','TMPDIR']) process.env[key]=temp
  report.inputs=inputs()
  report.playwright=require(meta).version
  report.node=process.version
  const files=new Map([...resources.keys()].map(k=>[k,fs.readFileSync(path.join(root,'src/ui',k))]))
  const browser=await chromium.launch({channel:'chrome',headless:true,
    args:['--disable-background-networking','--disable-component-update','--disable-sync','--disable-extensions']})
  try {
    report.chrome=browser.version()
    const c=await browser.newContext({offline:true,serviceWorkers:'block',locale:'zh-CN',
      viewport:{width:1280,height:800},acceptDownloads:false})
    const headers={'Content-Security-Policy':"default-src 'none'; style-src 'self'; script-src 'self'; media-src 'self'; base-uri 'none'; form-action 'none'"}
    await c.route('**/*',route=>{
      const url=route.request().url()
      const key=url===origin?'index.html':url.slice(origin.length)
      if(url.startsWith(origin) && files.has(key)) {
        return route.fulfill({status:200,headers,body:files.get(key),contentType:resources.get(key)+'; charset=utf-8'})
      }
      report.errors.push('unexpected resource')
      return route.abort()
    })
    const p=await c.newPage()
    p.on('pageerror',error=>report.errors.push(error.name))
    p.on('console',m=>{ if(m.type()==='error') report.errors.push('console error') })
    p.on('framenavigated',()=>report.documents++)
    await p.addInitScript(()=>{
      const bridge=new EventTarget()
      window.sent=[]
      bridge.postMessage = command=>window.sent.push(command)
      Object.defineProperty(window.chrome,'webview',{value:bridge})
      // Inject media events only for renderer state and protocol tests. No URL is fetched.
      window.players=[]
      let old
      const callbacks=new Map()
      const proto=HTMLVideoElement.prototype
      let id=0
      Object.defineProperties(proto,{
        src:{set(value){this.setAttribute('data-synthetic-src',value);window.players.push(this)},
             get(){return this.getAttribute('data-synthetic-src')||''}},
        play:{value:async function(){this.playing=true;this.dispatchEvent(new Event('play'));this.dispatchEvent(new Event('playing'))}},
        pause:{value:function(){if(!this.paused){this.playing=false;this.dispatchEvent(new Event('pause'))}}},
        paused:{get(){return !this.playing}},
        currentTime:{set(n){this.time=n;this.pending=true;this.dispatchEvent(new Event('seeking'))},get(){return this.time||0}},
        readyState:{get(){return 4}},duration:{get(){return 10}},
        seeking:{get(){return !!this.pending}},
        load:{value:function(){if(!this.src) this.flushed=true}},
        removeAttribute:{value:function(key){
          if(key==='src') Element.prototype.removeAttribute.call(this,'data-synthetic-src')
          Element.prototype.removeAttribute.call(this,key)
        }},
        requestVideoFrameCallback:{value:function(cb){callbacks.set(++id,cb);return id}},
        cancelVideoFrameCallback:{value:function(n){old=callbacks.get(n)||old;callbacks.delete(n)}}
      })
      window.present=t=>{
        const frame=[...callbacks.values()]
        callbacks.clear()
        for(const cb of frame) cb(performance.now(),{mediaTime:t})
      }
      window.seekDone=()=>{
        const v=window.players.at(-1)
        v.pending=false
        v.dispatchEvent(new Event('seeked'))
      }
      window.stale=()=>{
        const previous=window.players[0]
        previous.dispatchEvent(new Event('error'))
        previous.dispatchEvent(new Event('ended'))
        old?.(performance.now(),{mediaTime:4})
      }
    })
    p.setDefaultTimeout(3500)
    try {
      await exercise(p)
      assert.deepEqual(report.errors,[])
      assert.deepEqual(inputs(),report.inputs)
      report.passed=true
      report.phase='complete'
    } catch(error) {
      write('failure.png',await p.screenshot())
      write('failure.txt',String(error.stack))
      throw error
    } finally { await c.close() }
  } finally { await browser.close() }
}

run().catch(error=>{
  console.error(error.name,report.phase)
  process.exitCode=1
}).finally(()=>{
  if (folder) {
    const bytes=JSON.stringify(report,null,2)+'\n'
    write('result.json',bytes)
    console.log(report.phase,hash(bytes))
  }
})

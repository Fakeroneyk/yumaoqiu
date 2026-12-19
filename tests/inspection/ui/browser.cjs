'use strict'
// 109B3a UI tests. Isolated renderer with a synthetic WebView message transport.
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
const area = path.join(root,'.local','109b3-ui')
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
  const click = selector=>page.locator(selector).click()
  const visible = selector=>page.locator(selector).isVisible()
  const text = selector=>page.locator(selector).innerText()
  const press = key=>page.keyboard.press(key)
  const twice = selector=>page.locator(selector).evaluate(el=>{el.click();el.click()})
  const normal = ()=>page.setViewportSize({width:1280,height:800})
  const dialog = '#sourceDialog'
  const first = '#recordings li:first-child .inspectButton'
  const second = '#recordings li:nth-child(2) .inspectButton'
  const inspect = (seq=2,grant=1,index=0)=>latest('library.inspect:'+seq+':'+grant+':'+index)
  const archive = async (readOnly=false,list=rows,total=list.length)=>{
    await page.goto(origin)
    await send({id:'first',ok:true,rev:8,result:{archive:'1'.repeat(32),recordings:total,readOnly}})
    await send({type:'privacy',enabled:true,generation:1,canRelax:true,pending:false,saved:true,notice:'ready'})
    await send({type:'library',rows:list,offset:0,recordings:total,rev:8})
    assert.deepEqual(await commands(),['archive.status','ui.ready'])
  }
  const found = (seq,list=rows,extra={})=>send({type:'catalog',state:'found',seq,offset:0,
    recordings:list.length,matched:list.length,rows:list.map(rich),rev:8,...extra})
  const reply = (seq,state,data={})=>send({type:'source',seq,state,...data})
  const running = (seq,phase='waiting',done=0,total=0)=>reply(seq,'running',{phase,done,total})
  const success = (seq=2,n=1,extra={})=>reply(seq,'inspected',{rev:8,recordings:2,
    fingerprint:digest(n),mode:row(n).mode,...details,...extra})
  const empty = async ()=>{
    assert.equal(await visible('#inspectResult'),false)
    assert.equal(await page.locator('#inspectDuration').textContent(),'')
    assert.doesNotMatch(await text(dialog),/已读取主视频|合格|本次核对一致|可播放/)
  }
  const open = async (readOnly=false,reference=false)=>{
    await archive(readOnly)
    await click(reference?second:first)
    await latest('library.find:1:0:::')
    await found(1)
    await inspect(2,1,Number(reference))
    assert.ok(await visible(dialog))
  }
  const layouts = async name=>{
    for(const width of [1280,931,930,841,721,720,390,320]) {
      await page.setViewportSize({width,height:width===320?400:800})
      const modal=await visible(dialog)
      await page.evaluate(()=>{
        window.scrollTo(0,0)
        document.querySelector('#sourceDialog .panel-body').scrollTop=0
      })
      const file=name+'-'+width+'.png'
      const shot=await page.screenshot({fullPage:!modal})
      write(file,shot)
      report.shots[file]=hash(shot)
      const result=await page.evaluate(modal=>{
        const selector=modal
          ? '#sourceDialog :is(button,summary,.panel-body,.panel-actions,p,dd,dt,#inspectScope,progress)'
          : '#catalog :is(button,input,.filename,.record-value,.record-actions,.filesize,.digest)'
        const elements=[...document.querySelectorAll(selector)].filter(el=>el.getClientRects().length)
        const issues=[]
        for (const el of elements) {
          el.scrollIntoView({block:'nearest'})
          const box=el.getBoundingClientRect()
          const key=el.id||el.className
          if (box.left<-.5 || box.right>innerWidth+.5 || (!el.matches('input') && el.scrollWidth>el.clientWidth+1))
            issues.push(['width',key])
          if (el.matches('input,button,summary,dd,dt,#inspectScope') && !el.contains(
            document.elementFromPoint(box.x+box.width/2,box.y+box.height/2))) issues.push(['hit',key])
        }
        return {width:innerWidth,content:document.documentElement.scrollWidth,count:elements.length,issues}
      },modal)
      report.layouts.push({name,...result})
      assert.equal(result.width,width)
      assert.ok(result.count>=4 && result.content<=width)
      assert.deepEqual(result.issues,[])
    }
    await normal()
  }

  report.phase='entry'
  await archive()
  assert.equal(await page.locator('.inspectButton').count(),2)
  assert.equal(await text(first),'拍摄检查')
  await layouts('library')
  await twice(second)
  assert.deepEqual(await commands(),['archive.status','ui.ready','library.find:1:0:::'])
  await found(1,[...rows].reverse())
  assert.ok(!await visible(dialog))
  assert.match(await text('#searchNote'),/刷新/)
  await latest('library.find:1:0:::')
  await click(first)
  await found(2,[row(3),row(2)])
  assert.ok(!await visible(dialog))
  await latest('library.find:2:0:::')
  pass('both-modes-lazy-find-reject-swapped-homonyms')

  report.phase='managed'
  await archive()
  await page.locator('#findGoal').fill('未提交的检索条件')
  await page.locator(first).focus()
  await press('Enter')
  await found(1)
  await inspect()
  assert.equal(await text('#sourceTitle'),'拍摄检查')
  assert.equal(await text('#sourceName'),row(1).name)
  assert.match(await text('#sourceDigest'),/000000…000001/)
  assert.equal(await text('#sourceDialog .method'),'托管副本')
  assert.match(await text('#inspectScope'),/拍摄质量尚未检查/)
  await empty()
  for(const key of ['#sourceVerify','#sourceLocate','#sourceConfirm','#inspectRetry']) {
    assert.ok(!await visible(key))
    await twice(key)
  }
  for(const key of [first,second,'#refresh','#importPick','#findVideos','#findGoal','.sourceButton'])
    assert.ok(await page.locator(key).isDisabled())
  assert.equal(await text('#sourceStop'),'取消检查')
  await running(2)
  await running(2,'hash',1024,4096)
  assert.equal(await page.locator('#sourceProgress').evaluate(el=>el.position),.25)
  await layouts('progress')
  await running(2,'probe')
  assert.equal(await page.locator('#sourceProgress').evaluate(el=>el.position),-1)
  await inspect()
  await success()
  assert.equal(await text('#sourceStatus'),'已读取主视频')
  assert.match(await text('#inspectScope'),/拍摄质量尚未检查/)
  assert.match(await text('#inspectResult'),/主视频时长/)
  assert.equal(await text('#inspectDuration'),'00:00:09.999')
  assert.equal(await text('#inspectCodec'),'HEVC')
  assert.equal(await text('#inspectSize'),'1080 × 1920')
  assert.equal(await text('#inspectRotation'),'逆时针 90°')
  assert.equal(await text('#inspectFrames'),'300')
  assert.ok(!await visible('#sourceStop') && !await visible('#inspectRetry'))
  await layouts('result')
  await press('Escape')
  assert.equal(await page.locator(first).evaluate(el=>el===document.activeElement),true)
  assert.equal(await page.locator('#sourceName').textContent(),'')
  await empty()
  assert.equal(await page.locator('#findGoal').inputValue(),'未提交的检索条件')
  assert.equal(await text('.source-state'),'未核对')
  assert.deepEqual(await commands(),['archive.status','ui.ready','library.find:1:0:::','library.inspect:2:1:0','library.dismiss:2'])
  pass('managed-keyboard-lock-progress-rotate-close-filter')

  report.phase='reader'
  await open(true,true)
  for (const [i,[rotation,durationMs,time,angle,size]] of [
    ['0',10000,'00:00:10.000','无旋转（0°）','1920 × 1080'],
    ['180',0,'不足 1 毫秒','逆时针 180°','1920 × 1080'],
    ['270',90061001,'25:01:01.001','逆时针 270°','1080 × 1920'],
    ['unknown',Number.MAX_SAFE_INTEGER,'2501999792:59:00.991','方向待核','1920 × 1080']
  ].entries()) {
    if(i) await click(second)
    await inspect(2+i,1,1)
    await empty()
    assert.equal(await text('#sourceDialog .method'),'仅引用')
    assert.ok(!await visible('#sourceLocate'))
    await success(2+i,2,{rotation,durationMs,codec:'h264',stream:31,frames:20000000})
    assert.equal(await text('#inspectDuration'),time)
    assert.equal(await text('#inspectRotation'),angle)
    assert.equal(await text('#inspectSize'),size)
    assert.equal(await text('#inspectCodec'),'H.264')
    assert.equal(await text('#inspectFrames'),'20000000')
    if (rotation==='unknown') {
      assert.match(await text('#inspectResult'),/编码尺寸/)
      assert.doesNotMatch(await text('#inspectResult'),/显示尺寸/)
      await layouts('unknown')
    } else assert.match(await text('#inspectResult'),/显示尺寸/)
    await click('#sourceBack')
    await empty()
    assert.equal(await text('.source-state'),'未核对')
  }
  assert.deepEqual(await commands(),['archive.status','ui.ready','library.find:1:0:::',
    ...[2,3,4,5].flatMap(seq=>['library.inspect:'+seq+':1:1','library.dismiss:'+seq])])
  pass('reader-reference-all-angles-unknown-sub-millisecond-max-time')

  report.phase='prior-verification'
  await archive()
  await click('.sourceButton')
  await found(1)
  await click('#sourceVerify')
  await latest('library.verify:2:1:1')
  await reply(2,'verified',{fingerprint:digest(2),recordings:2,rev:8})
  await click('#sourceBack')
  assert.equal(await text('.source-state'),'本次一致')
  await click(second)
  await inspect(3,1,1)
  assert.equal(await text('.source-state'),'未核对')
  await reply(3,'failed',{hint:'missing'})
  await empty()
  await click('#sourceBack')
  assert.equal(await text('.source-state'),'待核对')
  await click('.sourceButton')
  assert.equal(await text('#sourceTitle'),'核对原片')
  assert.ok(!await visible('#inspectScope') && !await visible('#inspectRetry'))
  await twice('#inspectRetry')
  await latest('library.inspect:3:1:1')
  await click('#sourceVerify')
  await latest('library.verify:4:1:1')
  await success(4,2)
  await empty()
  assert.match(await text(dialog),/无效|刷新/)
  pass('failed-inspection-cannot-leave-positive-verification-badge')

  report.phase='prior-verification-cancel'
  await archive(true)
  await click('.sourceButton')
  await found(1)
  await click('#sourceVerify')
  await reply(2,'verified',{fingerprint:digest(2),recordings:2,rev:8})
  await click('#sourceBack')
  assert.equal(await text('.source-state'),'本次一致')
  await click(second)
  await inspect(3,1,1)
  await click('#sourceStop')
  await latest('library.stop:3')
  await reply(3,'cancelled')
  await click('#sourceBack')
  assert.equal(await text('.source-state'),'未核对')
  await click(second)
  await inspect(4,1,1)
  await success(4,2)
  assert.ok(await visible('#inspectResult'))
  await click('#sourceBack')
  assert.equal(await text('.source-state'),'未核对')
  pass('cancel-or-success-never-reuses-or-grants-verification')

  report.phase='retry'
  await open(true,true)
  let seq=2
  for (const [hint,message] of Object.entries({origin:/位置/,missing:/找不到/,changed:/不一致|变化/,
    denied:/权限|访问/,format:/无法确认主视频时长/,busy:/忙/,tool:/组件/})) {
    await reply(seq,'failed',{hint})
    await empty()
    assert.match(await text(dialog),message)
    assert.ok(await visible('#inspectRetry') && !await visible('#sourceLocate'))
    await twice('#inspectRetry')
    await inspect(++seq,1,1)
  }
  await success(seq,2)
  assert.ok(await visible('#inspectResult'))
  await click('#sourceBack')
  await click(first)
  await reply(++seq,'failed',{hint:'missing'})
  assert.match(await text(dialog),/托管/)
  assert.doesNotMatch(await text(dialog),/重新关联/)
  await empty()
  pass('failed-retry-format-identity-read-only-and-no-managed-relink')

  report.phase='cancel'
  await open()
  await press('Escape')
  await latest('library.stop:2')
  await running(2,'hash',2048,4096)
  assert.equal(await text('#sourceStatus'),'正在取消')
  await success()
  await empty()
  assert.match(await text(dialog),/已取消/)
  await click('#inspectRetry')
  await inspect(3)
  await twice('#sourceStop')
  await latest('library.stop:3')
  await reply(3,'cancelled')
  await click('#sourceBack')
  await success(3)
  await empty()
  await click(second)
  await inspect(4,1,1)
  await success(3)
  await empty()
  await success(4,2)
  assert.ok(await visible('#inspectResult'))
  await click('#sourceBack')
  assert.equal((await commands()).filter(c=>c.startsWith('library.stop')).length,2)
  pass('escape-double-stop-late-success-retry-new-selection')

  report.phase='stale'
  await open(true,true)
  await reply(2,'failed',{hint:'stale'})
  await success(2,2)
  assert.match(await text(dialog),/刷新/)
  assert.ok(!await visible('#inspectRetry'))
  await empty()
  await click('#sourceBack')
  await click(first)
  await latest('library.find:3:0:::')
  await found(3,rows,{rev:9})
  assert.ok(!await visible(dialog))
  await latest('library.find:3:0:::')
  await open()
  await reply(2,'failed',{hint:'expired'})
  assert.match(await text(dialog),/刷新/)
  assert.ok(!await visible('#inspectRetry'))
  pass('reader-stale-requires-fresh-grant')

  report.phase='malformed'
  const wrong = [{rev:7},{recordings:1},{fingerprint:digest(2)},{mode:'reference'},{state:'verified'},
    {state:'relinked'},{extra:true},{codec:'av1'},{width:0},{height:8193},{width:8192,height:4321},
    {width:true},{height:5.2},{rotation:90},{rotation:'360'},{frames:0},{frames:20000001},{frames:true},
    {stream:-1},{stream:32},{stream:false},{durationMs:1.1},{durationMs:-1},{durationMs:false},
    {durationMs:undefined},{durationMs:2**53}]
  for(const bad of wrong) {
    await open()
    await success(2,1,bad)
    await success()
    await empty()
    assert.match(await text(dialog),/无效|刷新/)
    assert.ok(!await visible('#inspectRetry'))
  }
  report.invalidResults=wrong.length
  await open()
  await reply(2,'verified',{rev:8,recordings:2,fingerprint:digest(1)})
  await empty()
  assert.match(await text(dialog),/无效|刷新/)
  await open()
  await reply(2,'failed',{hint:'origin'})
  assert.match(await text(dialog),/无效|刷新/)
  for (const [phase,done,total] of [['copy',0,0],['commit',0,0],['retry',0,0],['probe',0,1],
    ['waiting',true,0],['hash',4097,4096],['hash',0,4095]]) {
    await open()
    await running(2,phase,done,total)
    await latest('library.stop:2')
    await success()
    await empty()
    assert.match(await text(dialog),/无效|刷新/)
  }
  pass('strict-terminal-and-progress-fields-no-command-confusion')

  report.phase='draft'
  await archive()
  await page.locator('#findGoal').fill('接杀')
  await press('Enter')
  await found(1)
  await click('#recordings li:first-child .infoButton')
  await page.locator('#editGoal').fill('收拍回中')
  await click('#infoCheck')
  await click('#infoSave')
  await send({type:'catalog',seq:2,state:'failed',hint:'busy'})
  await click('#infoBack')
  await click(first)
  await latest('library.find:3:0:::'+Buffer.from('接杀').toString('base64'))
  await found(3)
  await inspect(4,3)
  await success(4)
  await click('#sourceBack')
  assert.equal(await page.locator('#findGoal').inputValue(),'接杀')
  assert.match(await text('#recordings li:first-child'),/核对草稿/)
  await click('#recordings li:first-child .infoButton')
  assert.match(await text('#infoCompare'),/收拍回中/)
  assert.match(await text('#infoCompare'),/接杀后回中/)
  pass('draft-and-applied-filter-survive-rebinding')

  report.phase='picker'
  await archive()
  await click('#importPick')
  await twice(first)
  await latest('library.pick')
  assert.ok(!await visible(dialog))
  await send({type:'import',seq:1,state:'cancelled',name:'',size:0,free:0,copyBytes:0,mode:'',phase:'',done:0,total:0,hint:''})
  assert.ok(await visible('#importPanel'))
  await click(first)
  await found(1)
  await inspect()
  await success()
  await click('#sourceBack')
  assert.match(await text('#importPanel'),/已取消/)
  assert.ok(await visible('#importPanel'))
  pass('picker-mutual-exclusion-and-keep-import-notice')

  report.phase='page'
  const batch=Array.from({length:20},(_,i)=>row(i+1))
  await archive(false,batch,22)
  await page.locator('#findGoal').fill('接杀')
  await press('Enter')
  await found(1,batch,{recordings:22,matched:22})
  await page.evaluate(()=>{window.old=document.querySelector('.inspectButton')})
  await click('#libraryNext')
  const last=[row(21),{...row(22),name:'长文件名'.repeat(59)+'.mp4'}]
  await found(2,last,{recordings:22,matched:22,offset:20})
  await page.evaluate(()=>{window.old.disabled=false;window.old.click()})
  assert.ok(!await visible(dialog))
  await click(second)
  await inspect(3,2,1)
  await success(3,22,{recordings:22})
  await page.setViewportSize({width:320,height:400})
  await click('#sourceFile summary')
  await layouts('expanded')
  await press('Escape')
  assert.equal(await text('#range'),'21–22 段')
  assert.ok(await page.locator(second).evaluate(el=>el===document.activeElement))
  pass('second-page-stale-button-long-name-and-keyboard')

  report.phase='keyboard'
  await page.setViewportSize({width:320,height:400})
  await open()
  await success()
  assert.equal(await page.evaluate(()=>document.activeElement.id),'sourceReport')
  await press('End')
  const inView = selector=>page.waitForFunction(selector=>{
    const element=document.querySelector(selector)
    const box=element.getBoundingClientRect()
    return element.contains(document.elementFromPoint(box.x+box.width/2,box.y+box.height/2))
  },selector)
  await inView('#inspectRotation')
  await press('Home')
  await inView('#inspectScope')
  for(const id of ['sampleStart','sampleOpen','sampleEnd','sourceBack']){
    await press('Tab')
    assert.equal(await page.evaluate(()=>document.activeElement.id),id)
  }
  await press('Enter')
  assert.ok(await page.locator(first).evaluate(el=>el===document.activeElement))
  pass('keyboard-can-review-result-and-limits-at-320')

  report.phase='timeout'
  await page.clock.install()
  await open()
  await page.clock.fastForward(21000)
  await latest('library.stop:2')
  assert.match(await text(dialog),/超时/)
  await success()
  await empty()
  assert.match(await text(dialog),/超时/)
  await open()
  await page.clock.fastForward(21000)
  await latest('library.stop:2')
  await page.clock.fastForward(21000)
  await success()
  await empty()
  assert.match(await text(dialog),/超时/)
  await click('#sourceBack')
  await click('#refresh')
  await latest('archive.status')
  pass('timeout-stop-timeout-refresh-ignore-success')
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
    const headers={'Content-Security-Policy':"default-src 'none'; style-src 'self'; script-src 'self'; base-uri 'none'; form-action 'none'"}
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

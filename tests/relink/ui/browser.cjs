'use strict'
// 109B2 UI tests. Isolated renderer with a synthetic WebView message transport.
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
const area = path.join(root,'.local','109b2-ui')
const write = (name,data)=>fs.writeFileSync(path.join(folder,name),data,{flag:'wx'})
const blank = {session:'',opponent:'',goal:''}
const labels = {session:'周六晚双打',opponent:'小周 / 小林',goal:'接杀后回中'}
const digest = n=>n.toString(16).padStart(64,'0')
const row = n=>({name:'合成训练 ' + n + '.mp4',mode:n%2?'managed':'reference',fingerprint:digest(n),size:1024*n})
const entry = (n,fields=labels,version=7,prior=blank)=>({...row(n),version,labels:fields,prior})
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
  const button='#recordings li:nth-child(2) .sourceButton'
  const current='#sourceDialog'
  const rows=[row(1),row(2)]
  const rich=[entry(1),entry(2)]
  const archive = async (readOnly=false,initial=rows,total=initial.length,id='first',rev=8)=>{
    if (id==='first') {
      await page.goto(origin)
      assert.equal(await page.locator('input').count(),0)
    }
    await send({id,ok:true,rev,result:{archive:'1'.repeat(32),recordings:total,readOnly}})
    await send({type:'privacy',enabled:true,generation:1,canRelax:true,pending:false,saved:true,notice:'ready'})
    await send({type:'library',rows:initial,offset:0,recordings:total,rev})
    if (id==='first') assert.deepEqual(await commands(),['archive.status','ui.ready'])
  }
  const found = (seq,list=rich,extras={})=>send({type:'catalog',state:'found',seq,
    offset:0,recordings:list.length,matched:list.length,rows:list,rev:8,...extras})
  const reply = (seq,state,data={})=>send({type:'source',seq,state,...data})
  const selected = (seq,data={})=>reply(seq,'selected',
    {name:'周六训练 Ａ２.mp4',size:row(2).size,fingerprint:digest(2),...data})
  const verified = (seq,data={})=>reply(seq,'verified',{rev:8,recordings:2,fingerprint:digest(2),...data})
  const open = async (readonly=false)=>{
    await archive(readonly)
    await click(button)
    await latest('library.find:1:0:::')
    await found(1)
    assert.ok(await visible(current))
  }
  const layouts = async name=>{
    for(const width of [1280,830,721,720,390,320]) {
      await page.setViewportSize({width,height:width===320?400:800})
      await page.evaluate(()=>{
        window.scrollTo(0,0)
        const body=document.querySelector('#sourceDialog .panel-body')
        if(body) body.scrollTop=0
      })
      const shot=await page.screenshot({fullPage:!await visible(current)})
      const file=name+'-'+width+'.png'
      write(file,shot)
      report.shots[file]=hash(shot)
      const info=await page.evaluate(()=>{
        const modal=document.querySelector('#sourceDialog').open
        const selector=modal
          ? '#sourceDialog :is(button,summary,.panel-body,.panel-actions,p)'
          : '#catalog :is(input,button,.record-value), #recordings .filename, #pagination, #searchSummary'
        const elements=[...document.querySelectorAll(selector)].filter(el=>el.getClientRects().length)
        const issues=[]
        for(const el of elements) {
          el.scrollIntoView({block:'center',inline:'nearest'})
          const box=el.getBoundingClientRect()
          if (box.left<-.5 || box.right>innerWidth+.5 || (el.tagName!=='INPUT' && el.scrollWidth>el.clientWidth+1))
            issues.push(['width',el.id||el.className])
          if (!el.disabled && el.matches('input,button,summary') && !el.contains(document.elementFromPoint(
            box.x+box.width/2,box.y+box.height/2))) issues.push(['hit',el.id||el.className])
        }
        return {width:innerWidth,content:document.documentElement.scrollWidth,count:elements.length,issues}
      })
      report.layouts.push({name,...info})
      assert.equal(info.width,width)
      assert.ok(info.count>=3 && info.content<=info.width)
      assert.deepEqual(info.issues,[])
    }
    await normal()
  }

  report.phase='first-page'
  await archive()
  assert.equal(await page.locator('.sourceButton').count(),1)
  assert.match(await text('#recordings li:last-child'),/未核对/)
  await layouts('list')
  await page.locator(button).focus()
  await press('Enter')
  await latest('library.find:1:0:::')
  await found(1,[...rich].reverse())
  assert.ok(!await visible(current))
  assert.match(await text('#searchNote'),/未更新/)
  pass('reference-only-and-swapped-row')

  report.phase='verify'
  await open()
  assert.equal(await text('#sourceName'),row(2).name)
  assert.match(await text('#sourceDigest'),/000000…000002/)
  assert.ok(await visible('#sourceVerify') && await visible('#sourceLocate'))
  await twice('#sourceVerify')
  await latest('library.verify:2:1:1')
  assert.equal((await commands()).length,4)
  assert.ok(await page.locator('#refresh').isDisabled())
  assert.ok(await page.locator('.infoButton').first().isDisabled())
  await reply(2,'running',{phase:'hash',done:1024,total:2048})
  assert.equal(await page.locator('#sourceProgress').evaluate(el=>el.position),.5)
  await verified(1)
  assert.ok(await visible('#sourceStop'))
  await layouts('progress')
  await verified(2)
  assert.equal(await text('#sourceStatus'),'本次核对一致')
  assert.ok(!await visible('#sourceStop'))
  await press('Escape')
  assert.equal(await page.evaluate(()=>document.activeElement.className.includes('sourceButton')),true)
  assert.match(await text('#recordings li:last-child'),/本次一致/)
  await click('#refresh')
  await latest('archive.status')
  await archive(false,rows,2,'again',8)
  assert.match(await text('#recordings li:last-child'),/未核对/)
  pass('keyboard-hash-late-reply-refresh')

  report.phase='read-only'
  await open(true)
  assert.ok(!await visible('#sourceLocate'))
  await twice('#sourceLocate')
  await latest('library.find:1:0:::')
  await click('#sourceVerify')
  await latest('library.verify:2:1:1')
  await verified(2)
  assert.ok(!await visible('#sourceLocate'))
  await click('#sourceBack')
  assert.ok(!await visible(current))
  pass('read-only-verify-no-write')

  report.phase='retry'
  await open()
  const failures = {origin:/位置记录/,missing:/找不到原片/,busy:/忙|占用/,denied:/权限|访问/,changed:/变化|不一致/}
  let seq=1
  for (const [hint,match] of Object.entries(failures)) {
    await click('#sourceVerify')
    await latest('library.verify:'+(++seq)+':1:1')
    await reply(seq,'failed',{hint})
    assert.match(await text(current),match)
    assert.ok(await visible('#sourceLocate') && await visible('#sourceVerify'))
  }
  await click('#sourceVerify')
  await latest('library.verify:'+(++seq)+':1:1')
  await press('Escape')
  await latest('library.stop:'+seq)
  assert.ok(await visible(current))
  await reply(seq,'cancelled')
  assert.ok(await visible('#sourceVerify'))
  pass('retry-failure-reasons-cancel')

  report.phase='locate'
  await open()
  await click('#sourceLocate')
  await latest('library.locate:2:1:1')
  await reply(2,'cancelled')
  assert.ok(await visible('#sourceLocate'))
  await click('#sourceLocate')
  await latest('library.locate:3:1:1')
  await selected(3)
  assert.equal(await text('#sourceCandidate'),'周六训练 Ａ２.mp4')
  assert.match(await text(current),/不复制|不会复制/)
  assert.ok(await visible('#sourceConfirm'))
  await latest('library.locate:3:1:1')
  await press('Escape')
  await latest('library.stop:3')
  await reply(3,'cancelled')
  assert.ok(!await visible('#sourceConfirm') && await visible('#sourceLocate'))
  await click('#sourceLocate')
  await selected(4)
  await twice('#sourceConfirm')
  await latest('library.relink:5:4')
  assert.equal((await commands()).filter(x=>x.startsWith('library.relink:')).length,1)
  await reply(5,'failed',{hint:'changed'})
  assert.match(await text(current),/不一致|变化/)
  assert.ok(await visible('#sourceLocate') && !await visible('#sourceConfirm'))
  pass('cancel-locate-and-confirm-mismatch')

  report.phase='filter'
  await archive()
  await page.locator('#findGoal').fill('接杀')
  await press('Enter')
  const match = '0:::'+Buffer.from('接杀').toString('base64')
  await latest('library.find:1:'+match)
  await found(1)
  await click(button)
  await click('#sourceLocate')
  await latest('library.locate:2:1:1')
  await selected(2)
  await click('#sourceConfirm')
  await latest('library.relink:3:2')
  await reply(3,'running',{phase:'commit',done:0,total:0})
  await click('#sourceStop')
  await latest('library.stop:3')
  await reply(3,'relinked',{fingerprint:digest(2),rev:9,recordings:2})
  await latest('library.find:4:'+match)
  await found(4,[{...rich[1],name:'周六训练 Ａ２.mp4'},rich[0]],{rev:9})
  assert.ok(!await visible(current))
  assert.match(await text('#searchNote'),/已重新关联原片/)
  assert.equal(await page.locator('#findGoal').inputValue(),'接杀')
  assert.match(await text('#recordings li:first-child'),/周六训练 Ａ２/)
  assert.match(await text('#recordings li:first-child'),/接杀后回中/)
  assert.equal(await text('#count'),'2 段')
  assert.equal((await commands()).some(c=>c.includes('mp4')||c.includes(digest(2))||c.startsWith('library.import:')),false)
  pass('late-cancel-after-commit-filter-reset')

  report.phase='pagination'
  const wholePage = Array.from({length:20},(_,i)=>entry(i+1))
  await archive(false,wholePage.map((_,i)=>row(i+1)),22)
  await page.locator('#findGoal').fill('接杀')
  await press('Enter')
  await found(1,wholePage,{recordings:22,matched:22})
  await page.evaluate(()=>{ window.oldAccess = document.querySelector('.sourceButton') })
  await click('#libraryNext')
  await latest('library.find:2:20:::' + Buffer.from('接杀').toString('base64'))
  await found(2,[entry(21),entry(22)],{recordings:22,matched:22,offset:20})
  await page.evaluate(()=>{ window.oldAccess.disabled = false; window.oldAccess.click() })
  assert.ok(!await visible(current))
  await click(button)
  await click('#sourceLocate')
  await latest('library.locate:3:2:1')
  const target = {size:row(22).size,fingerprint:digest(22)}
  await selected(3,target)
  await page.locator('#sourceConfirm').focus()
  await press('Enter')
  await latest('library.relink:4:3')
  await reply(4,'relinked',{fingerprint:digest(22),rev:9,recordings:22})
  await latest('library.find:5:'+match)
  await found(5,wholePage,{recordings:22,matched:22,rev:9})
  assert.equal(await text('#range'),'1–20 段')
  await click(button)
  await click('#sourceVerify')
  await latest('library.verify:6:5:1')
  await verified(6,{rev:9,recordings:22})
  assert.equal(await text('#sourceStatus'),'本次核对一致')
  pass('filtered-second-page-old-button-and-new-grant')

  report.phase='draft'
  await archive()
  const info = '#recordings li:nth-child(2) .infoButton'
  await click(info)
  await found(1)
  await page.locator('#editGoal').fill('收拍回中')
  await click('#infoCheck')
  await click('#infoSave')
  await send({type:'catalog',seq:2,state:'failed',hint:'busy'})
  await click('#infoBack')
  assert.match(await text(info),/草稿/)
  await click(button)
  await found(3)
  await click('#sourceVerify')
  await latest('library.verify:4:3:1')
  await verified(4)
  await click('#sourceLocate')
  await latest('library.locate:5:3:1')
  await selected(5)
  await click('#sourceConfirm')
  await reply(6,'relinked',{fingerprint:digest(2),rev:9,recordings:2})
  await latest('library.find:7:0:::')
  await send({type:'catalog',seq:7,state:'failed',hint:'busy'})
  assert.match(await text('#searchNote'),/已重新关联原片.*尚未更新/)
  assert.match(await text(info),/草稿/)
  await click('#refresh')
  const renamed = '周六训练 Ａ２.mp4'
  await archive(false,[row(1),{...row(2),name:renamed}],2,'again',9)
  await click(info)
  await latest('library.find:8:0:::')
  await found(8,[entry(1),{...entry(2),name:renamed}],{rev:9})
  assert.match(await text('#infoCompare'),/接杀后回中/)
  assert.match(await text('#infoCompare'),/收拍回中/)
  pass('draft-survives-relink-list-error-and-refresh')

  report.phase='progress'
  await open()
  await click('#sourceLocate')
  await reply(2,'failed',{hint:'changed'})
  await click('#sourceLocate')
  await latest('library.locate:3:1:1')
  await selected(3)
  await click('#sourceConfirm')
  await reply(4,'failed',{hint:'expired'})
  assert.match(await text(current),/选择已过期/)
  assert.ok(!await visible('#sourceConfirm'))
  await click('#sourceLocate')
  await latest('library.locate:5:1:1')
  await selected(5)
  await click('#sourceConfirm')
  await latest('library.relink:6:5')
  for (const phase of ['waiting','retry','probe']) {
    await reply(6,'running',{phase,done:0,total:0})
    assert.equal(await page.locator('#sourceProgress').evaluate(el=>el.position),-1)
  }
  await reply(6,'running',{phase:'hash',done:512,total:2048})
  await send({type:'import',state:'failed',seq:100,hint:'stale'})
  assert.equal(await page.locator('#sourceProgress').evaluate(el=>el.position),.25)
  // BUG-157: keep the file under verification identifiable until the job ends.
  assert.ok(await visible('#sourceCandidate'))
  assert.equal(await text('#sourceCandidate'),'周六训练 Ａ２.mp4')
  assert.equal(await text('#sourceName'),row(2).name)
  await layouts('relink')
  await press('Escape')
  await latest('library.stop:6')
  await reply(6,'cancelled')
  assert.equal(await page.locator('#sourceCandidate').textContent(),'')
  await click('#sourceVerify')
  await latest('library.verify:7:1:1')
  await verified(7)
  await click('#sourceBack')
  await click(info)
  assert.ok(await visible('#infoDialog'))
  await latest('library.verify:7:1:1')
  pass('expired-reselect-cancel-progress-keep-info-access')

  report.phase='bad-replies'
  for (const wrong of [{fingerprint:digest(1)},{rev:7},{recordings:1},{other:true}]) {
    await open()
    await click('#sourceVerify')
    await verified(2,wrong)
    assert.doesNotMatch(await text(current),/本次核对一致/)
    await verified(2)
    assert.doesNotMatch(await text(current),/本次核对一致/)
  }
  for(const wrong of [{name:'..\\x.mp4'},{fingerprint:digest(1)},{size:1024},{size:true}]) {
    await open()
    await click('#sourceLocate')
    await selected(2,wrong)
    assert.ok(!await visible('#sourceConfirm'))
    await latest('library.stop:2')
    await reply(2,'cancelled')
  }
  await open()
  await click('#sourceLocate')
  await selected(2)
  await click('#sourceConfirm')
  await reply(3,'relinked',{fingerprint:digest(2),rev:8,recordings:2})
  assert.doesNotMatch(await text('#searchNote'),/已重新关联/)
  assert.ok(!(await commands()).includes('library.find:4:0:::'))
  pass('malformed-identity-count-size-path-rev')

  report.phase='progress-errors'
  for (const wrong of [{phase:'copy'},{phase:'commit'},{total:22},{done:true},{done:2049},{extra:'x'}]) {
    await open()
    await click('#sourceVerify')
    await reply(2,'running',{phase:'hash',done:1,total:2048,...wrong})
    await latest('library.stop:2')
    await reply(2,'cancelled')
    assert.match(await text(current),/无效|刷新/)
  }
  pass('strict-progress-envelope')

  report.phase='stale'
  await open()
  await click('#sourceVerify')
  await reply(2,'failed',{hint:'stale'})
  assert.match(await text(current),/刷新/)
  assert.ok(!await visible('#sourceVerify'))
  await click('#sourceBack')
  await click(button)
  await latest('library.find:3:0:::')
  pass('stale-requires-fresh-page')

  report.phase='narrow'
  const long='长文件名'.repeat(58)+'_周六.mp4'
  await archive(false,[row(1),{...row(2),name:long}])
  await click(button)
  await found(1,[entry(1),{...entry(2),name:long}])
  await layouts('source')
  await click('#sourceLocate')
  await selected(2,{name:'新'.repeat(236)+'&x.mp4'})
  await layouts('confirm')
  await page.setViewportSize({width:320,height:400})
  await click('#sourceChosen summary')
  assert.equal(await page.locator('#sourceChosen').evaluate(el=>el.open),true)
  assert.ok(await page.locator('#sourceCandidate').evaluate(el=>el.scrollWidth<=el.clientWidth+1))
  assert.ok(await page.locator('#sourceConfirm').evaluate(el=>el.getBoundingClientRect().bottom<=innerHeight))
  assert.equal(await page.locator('#sourceCandidate').textContent(),'新'.repeat(236)+'&x.mp4')
  await click('#sourceStop')
  await reply(2,'cancelled')
  await click('#sourceBack')
  pass('long-name-layout')

  report.phase='timeout'
  await page.clock.install()
  await open()
  await click('#sourceVerify')
  await page.clock.fastForward(25000)
  await latest('library.stop:2')
  await reply(2,'cancelled')
  assert.match(await text(current),/超时/)
  assert.ok(await visible('#sourceBack'))
  await click('#sourceBack')
  await click('#refresh')
  await latest('archive.status')
  pass('timeout-stop-and-refresh')

  await normal()
  await open()
  await click('#sourceLocate')
  await page.clock.fastForward(50000)
  await latest('library.locate:2:1:1')
  await selected(2)
  await click('#sourceConfirm')
  await page.clock.fastForward(21000)
  await latest('library.stop:3')
  await page.clock.fastForward(21000)
  assert.match(await text(current),/超时/)
  assert.ok(await visible('#sourceBack'))
  await reply(3,'relinked',{fingerprint:digest(2),rev:9,recordings:2})
  assert.doesNotMatch(await text('#searchNote'),/已重新关联/)
  await click('#sourceBack')
  await click('#refresh')
  await latest('archive.status')
  pass('picker-waits-for-user-stop-timeout-late-relink')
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

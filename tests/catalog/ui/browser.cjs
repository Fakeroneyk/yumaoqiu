'use strict'
// 109B1 UI tests. Isolated renderer with a synthetic WebView message transport.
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
const area = path.join(root,'.local','109b1-ui')
const write = (name,data)=>fs.writeFileSync(path.join(folder,name),data,{flag:'wx'})
const blank = {session:'',opponent:'',goal:''}
const labels = {session:'周六晚双打',opponent:'小周 / 小林',goal:'接杀后回中'}
const digest = n=>n.toString(16).padStart(64,'0')
const row = n=>({name:'合成训练 ' + n + '.mp4',mode:n%2?'managed':'reference',fingerprint:digest(n),size:1024*n})
const entry = (n,fields=labels,version=7,prior=blank)=>({...row(n),version,labels:fields,prior})
const page1 = Array.from({length:20},(_,i)=>row(i+1))
const batch = page1.map((_,i)=>entry(i+1))
const parts = labels=>['session','opponent','goal'].map(key=>Buffer.from(labels[key]).toString('base64')).join(':')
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
  const fill = (selector,value)=>page.locator(selector).fill(value)
  const value = selector=>page.locator(selector).inputValue()
  const first = '#recordings li:first-child .infoButton'
  const edit = '#infoDialog'
  const press = key=>page.keyboard.press(key)
  const twice = selector=>page.locator(selector).evaluate(el=>{el.click();el.click()})
  const normal = ()=>page.setViewportSize({width:1280,height:800})
  const layouts = async (name, widths=[1280,830,720,390,320])=>{
    for(const width of widths) {
      await page.setViewportSize({width,height:width===320?400:800})
      await page.evaluate(()=>{
        window.scrollTo(0,0)
        const body=document.querySelector('#infoDialog .panel-body')
        if(body) body.scrollTop=0
      })
      const shot=await page.screenshot({fullPage:!await visible(edit)})
      const file=name+'-'+width+'.png'
      write(file,shot)
      report.shots[file]=hash(shot)
      const info=await page.evaluate(()=>{
        const selector=document.querySelector('#infoDialog').open
          ? '#infoDialog :is(input,button,.comparison,.record-value,.panel-body,.panel-actions,p)'
          : '#catalog :is(input,button,.record-value), #recordings .filename, #pagination, #searchSummary'
        const elements=[...document.querySelectorAll(selector)].filter(el=>el.getClientRects().length)
        const issues=[]
        for(const el of elements) {
          el.scrollIntoView({block:'center',inline:'nearest'})
          const box=el.getBoundingClientRect()
          if (box.left<-.5 || box.right>innerWidth+.5 || (el.tagName!=='INPUT' && el.scrollWidth>el.clientWidth+1))
            issues.push(['width',el.id||el.className])
          if (!el.disabled && el.matches('input,button') && !el.contains(document.elementFromPoint(
            box.x+box.width/2,box.y+box.height/2))) issues.push(['hit',el.id||el.className])
        }
        return {width:innerWidth, content:document.documentElement.scrollWidth, count:elements.length,issues}
      })
      report.layouts.push({name,...info})
      assert.equal(info.width,width)
      assert.ok(info.count>=3 && info.content<=info.width)
      assert.deepEqual(info.issues,[])
    }
    await normal()
  }
  let rev, total, seq
  const archive = async (rows=page1, count=43, readOnly=false, id='first', version=50)=>{
    rev=version; total=count
    if (id==='first') {
      seq=0
      await page.goto(origin)
      assert.equal(await page.locator('input').count(),0)
    }
    await send({id,ok:true,rev,result:{archive:'1'.repeat(32),recordings:total,readOnly}})
    await send({type:'privacy',enabled:true,generation:1,canRelax:true,pending:false,saved:true,notice:'ready'})
    await send({type:'library',rows,offset:0,recordings:total,rev})
    const all=await commands()
    if (id==='first') assert.deepEqual(all,['archive.status','ui.ready'])
  }
  const find = async (labels=blank,offset=0)=>latest('library.find:' + (++seq) + ':' + offset + ':' + parts(labels))
  const found = (rows,matched=total,offset=0,data={})=>
    send({type:'catalog',seq,state:'found',rev,recordings:total,matched,offset,rows,...data})
  const saved = (index,extra={})=>send({type:'catalog',seq,state:'saved',rev:rev+1,recordings:total,
    fingerprint:digest(index),version:rev+1,...extra})
  const failed = hint=>send({type:'catalog',seq,state:'failed',hint})
  const annotate = async (index,version,labels,findSeq=seq)=>
    latest('library.annotate:' + (++seq) + ':' + findSeq + ':' + index + ':' + version + ':' + parts(labels))

  report.phase='empty'
  await archive([],0)
  assert.ok(!await visible('#catalogSearch'))
  await archive()
  assert.equal(await page.locator('.infoButton').count(),20)
  assert.equal(await text('#count'),'43 段')
  await click('#libraryNext')
  await latest('library.next')
  await send({type:'library',rows:page1,offset:20,recordings:total,rev})
  await click(first)
  await find(blank,20)
  await found([...batch].reverse(),total,20)
  assert.equal(await visible(edit),false)
  assert.match(await text('#searchNote'),/未更新/)
  pass('legacy-page-and-reject-swapped-row')

  report.phase='paging'
  const filter={session:'周六',opponent:'小周',goal:'接杀'}
  await fill('#findSession','　周六  ')
  await fill('#findOpponent',filter.opponent)
  await fill('#findGoal',filter.goal)
  await press('Enter')
  await find(filter)
  const n=(await commands()).length
  for(const selector of ['#clearFilters','#importPick','#refresh','#findVideos',first]) await twice(selector)
  assert.equal((await commands()).length,n)
  await found([],0,0,{seq:seq-1})
  assert.ok(await page.locator('#findVideos').isDisabled())
  await found(batch,21)
  assert.match(await text('#searchSummary'),/匹配 21 段，共 43 段/)
  assert.equal(await value('#findSession'),'周六')
  await twice('#libraryNext')
  await find(filter,20)
  await found([entry(43)],21,20)
  assert.equal(await page.locator('li').count(),1)
  assert.ok(await page.locator('#libraryNext').isDisabled())
  assert.match(await text('#recordings'),/合成训练 43/)
  await layouts('matched')
  pass('all-fields-keyboard-21-of-43')
  pass('ignore-late-and-prevent-double-submit')

  report.phase='edit'
  await page.locator(first).focus()
  await press('Enter')
  assert.equal(await visible(edit),true)
  assert.match(await text('#infoName'),/43/)
  await click('#infoCheck')
  assert.match(await text('#infoNote'),/无需保存/)
  await click('#infoClear')
  await click('#infoCheck')
  assert.equal(await page.locator('#infoCompare .change').count(),3)
  await press('Escape')
  assert.ok(await visible('#infoFields'))
  await press('Escape')
  assert.ok(!await visible(edit))
  assert.ok(await page.locator(first).evaluate(e=>e===document.activeElement))
  await click(first)
  await click('#infoRestore')
  assert.equal(await value('#editSession'),'')
  await click('#infoCheck')
  await twice('#infoSave')
  await annotate(0,7,blank)
  await press('Escape')
  assert.ok(await visible(edit))
  await saved(43)
  rev++
  await find(filter,20)
  await found([],20,20)
  await find(filter)
  await found(batch,20)
  assert.ok(!await visible('#pagination'))
  assert.match(await text('#searchNote'),/已保存/)
  pass('unchanged-cancel-compare-restore')
  pass('versioned-save-and-empty-last-page')

  report.phase='no-match'
  await fill('#findGoal','不存在')
  await click('#findVideos')
  await find({...filter,goal:'不存在'})
  await found([],0)
  assert.match(await text('#noMatches'),/没有匹配的录像/)
  assert.equal(await text('#count'),'43 段')
  assert.ok(await visible('#importPick'))
  await click('#clearFilters')
  await find()
  await found(batch)
  assert.equal(await value('#findOpponent'),'')
  assert.ok(!await visible('#noMatches'))
  pass('no-match-clear')

  report.phase='validation'
  const rich={session:'🏸'.repeat(80),opponent:'<img src=x>',goal:'A'.repeat(80)}
  const publicRow={...row(1),name:'双打'+'B'.repeat(220)+'.mp4'}
  await archive([publicRow],1)
  const missing={...entry(1,blank,0,null),...publicRow}
  for(const invalid of ['a'.repeat(81),'\u202e','x\u0085x','x\u2067x']) {
    await fill('#findSession',invalid)
    await click('#findVideos')
    assert.match(await text('#searchNote'),/80/)
    assert.equal((await commands()).length,2)
  }
  await click('#clearFilters')
  await find()
  await found([missing])
  await click(first)
  await click('#infoFile summary')
  assert.equal(await text('#infoName'),publicRow.name)
  await click('#infoFile summary')
  assert.ok(await page.locator('#infoRestore').isDisabled())
  await fill('#editSession','🏸'.repeat(81))
  await click('#infoCheck')
  assert.match(await text('#infoNote'),/80/)
  for (const key of ['Session','Opponent','Goal']) await fill('#edit'+key,rich[key.toLowerCase()])
  await layouts('fields')
  await click('#infoCheck')
  await layouts('compare')
  assert.equal(await page.locator('img').count(),0)
  await click('#infoSave')
  await annotate(0,0,rich)
  await saved(1)
  rev++
  await find()
  const changed={...missing,labels:rich,version:rev,prior:blank}
  await found([changed])
  assert.equal(await page.locator('img').count(),0)
  assert.match(await text('#recordings'),/<img src=x>/)
  await layouts('labels')
  pass('zero-version-utf8-base64-html-text')
  pass('reject-bidi-and-81-scalars')

  report.phase='conflict'
  await click(first)
  await click('#infoClear')
  await fill('#editSession','保留草稿')
  await click('#infoCheck')
  await click('#infoSave')
  const draft={...blank,session:'保留草稿'}
  await annotate(0,rev,draft)
  await failed('stale')
  assert.equal(await value('#editSession'),'保留草稿')
  assert.ok(await page.locator('#editSession').evaluate(el=>el.readOnly))
  assert.match(await text('#infoNote'),/刷新/)
  await click('#infoBack')
  await click('#refresh')
  await latest('archive.status')
  await archive([publicRow],1,false,'renewed',rev+1)
  assert.match(await text(first),/草稿/)
  await click(first)
  await find()
  await found([{...changed,labels,prior:rich,version:rev}])
  assert.match(await text('#infoCompare'),/周六晚双打/)
  assert.match(await text('#infoCompare'),/保留草稿/)
  await click('#infoSave')
  await annotate(0,rev,draft)
  await saved(2)
  assert.ok(await visible(edit))
  assert.match(await text('#infoNote'),/未确认/)
  await click('#infoBack')
  await click(first)
  await find()
  await found([{...changed,labels,prior:rich,version:rev}])
  await click('#infoSave')
  await annotate(0,rev,draft)
  await failed('denied')
  assert.match(await text('#infoNote'),/档案暂不支持/)
  await click('#infoBack')
  pass('stale-refresh-and-preserve-draft')
  pass('reject-wrong-fingerprint-and-denied')
  await click('#refresh')
  await archive([publicRow],1,true,'readonly',rev)
  await click(first)
  await find()
  await found([{...changed,labels,prior:rich,version:rev}])
  assert.equal(await value('#editSession'),labels.session)
  assert.ok(!await visible('#infoCheck') && !await visible('#infoSave'))
  await press('Escape')
  await click('#refresh')
  await archive([publicRow],1,false,'writable',rev)
  assert.match(await text(first),/草稿/)
  pass('read-only-refresh-retains-draft-and-shows-saved-values')

  report.phase='negative'
  await archive([row(1)],1)
  const malformed=[
    {extra:'invalid'}, {version:0}, {prior:null}, {version:rev+1}, {version:true},
    {labels:{...blank,unknown:'x'}}, {labels:{...blank,goal:'x'.repeat(81)}},
    {labels:{...blank,goal:'\u202e'}}, {labels:{...blank,goal:' trail'}}, {prior:{...blank,session:false}}
  ]
  for (const extra of malformed) {
    await click('#findVideos')
    await find()
    await found([{...entry(1),...extra}])
    assert.match(await text('#searchNote'),/未更新/)
    assert.match(await text('#recordings'),/合成训练 1/)
  }
  await click('#findVideos')
  await find()
  await failed('timeout')
  await found([entry(1)])
  assert.ok(!await visible('.record-labels'))
  pass('invalid-row-and-late-after-timeout')
  await archive([row(1)],1,false,'first',1e12)
  await click('#findVideos')
  await find()
  await found([entry(1,labels,1e12)])
  assert.match(await text('#searchNote'),/未更新/)
  await archive([row(1)],1,false,'first',1e12-1)
  await click(first)
  await find()
  await found([entry(1,labels,rev)])
  await click('#infoClear')
  await click('#infoCheck')
  await click('#infoSave')
  await annotate(0,rev,blank)
  await saved(1)
  assert.match(await text('#infoNote'),/未确认/)
  pass('reject-version-limit')

  report.phase='readonly'
  await archive([row(2)],1,true)
  await click(first)
  await find()
  await found([entry(2)])
  assert.equal(await page.locator('#editGoal').evaluate(el=>el.readOnly),true)
  assert.ok(!await visible('#infoCheck') && !await visible('#infoOptions'))
  await twice('#infoSave')
  await press('Escape')
  await latest('library.find:1:0:::')
  pass('read-only-view')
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

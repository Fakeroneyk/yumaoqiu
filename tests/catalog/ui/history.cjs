'use strict'
// 109B3d history UI tests. Isolated renderer with a synthetic WebView message transport.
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
const area = path.join(root,'.local','152-ui')
const write = (name,data)=>fs.writeFileSync(path.join(folder,name),data,{flag:'wx'})
const blank = {session:'',opponent:'',goal:''}
const recordings=[1,2].map(n=>({
  name:'双打训练 & 录像 '+ 'A'.repeat(206)+'.mp4', mode:n===1?'reference':'managed', size:1088,
  fingerprint:'aabbcc'+String(n).repeat(52)+'ddeeff'
}))
const listed=recordings.map(r=>({...r,labels:blank,version:0,prior:null}))
const rev=999999999999
const clip={stream:0,startTicks:'0',stopTicks:'600000',firstPts:'-9007199254740993',frames:300}
const base={
  clip,version:10,previous:0,restore:0,cameraVersion:null,courtVersion:null,observed:true,
  answers:{court:'good',feet:'unknown',far:'unknown',shake:'adjust'},origins:{court:10,feet:0,far:0,shake:10}
}
const chain=[base,
  {...base,version:11,previous:10,observed:false,
    answers:{...base.answers,court:'unknown',feet:'good'},origins:{...base.origins,court:0,feet:11}},
  {...base,version:12,previous:11,restore:10,observed:false}
]
for(let version=13;version<=30;version++) chain.push({
  ...base,version,previous:version-1,observed:false,
  answers:{...base.answers,court:version%2?'adjust':'good'},origins:{...base.origins,court:version}
})
chain.reverse()
const alternate={...clip,startTicks:'1',stopTicks:'600001',firstPts:'-9007199254740992'}
const last={...clip,stream:31,frames:1,startTicks:'9007199254740992',stopTicks:'9007199254740993',firstPts:'0'}
const all=[
  {...base,version:rev,clip:last,observed:false,answers:{...base.answers,shake:'unknown'},
    origins:{...base.origins,court:rev,shake:0}},
  {...base,version:31,clip:alternate,origins:{...base.origins,court:31,shake:31}},
  ...chain
]
const normal={width:1280,height:800}
let folder

function inputs() {
  const capture = {script:hash(fs.readFileSync(__filename))}
  for(const key of resources.keys()) capture[key]=hash(fs.readFileSync(path.join(root,'src/ui',key)))
  return capture
}

async function exercise(page) {
  const pass = name=>report.checks.push(name)
  const send = data=>page.evaluate(data=>window.chrome.webview.dispatchEvent(new MessageEvent('message',{data})),data)
  const loc=s=>page.locator(s)
  const press=key=>page.keyboard.press(key)
  const click=s=>loc(s).click()
  const text=s=>loc(s).innerText()
  const visible=s=>loc(s).isVisible()
  const focused=s=>loc(s).evaluate(el=>el===document.activeElement)
  const buttons=loc('.historyButton')
  const first='#historyRows > li:first-child'
  const rows=loc('#historyRows > li')
  const commands=()=>page.evaluate(()=>window.sent.splice(0))
  const expect=async(...wanted)=>assert.deepEqual(await commands(),wanted)
  let seq,grant
  const start=async(readOnly=false)=>{
    seq=grant=0
    await page.goto(origin)
    await send({id:'first',ok:true,rev,result:{archive:'1'.repeat(32),recordings:2,readOnly}})
    await send({type:'privacy',enabled:true,generation:1,canRelax:!readOnly,pending:false,saved:true,notice:'ready'})
    await send({type:'library',rows:recordings,offset:0,recordings:2,rev})
    await expect('archive.status','ui.ready')
    assert.equal(await buttons.count(),2)
  }
  const bind=async(entries=listed)=>{
    grant=++seq
    await expect('library.find:'+grant+':0:::')
    await send({type:'catalog',seq,state:'found',rev,offset:0,recordings:2,matched:2,rows:entries})
  }
  const open=async(index=0)=>{
    await buttons.nth(index).focus()
    await press('Enter')
    if(!grant) await bind()
    await expect('library.history:'+(++seq)+':'+grant+':'+index)
    assert.ok(await visible('#historyDialog'))
    assert.equal(await text('#historyName'),recordings[index].name)
    assert.match(await text('#historyDigest'),/aabbcc.*ddeeff/)
    assert.ok(await loc('#refresh').isDisabled())
    assert.equal(await rows.count(),0)
  }
  const action=async(selector,op,row='')=>{
    await click(selector)
    await expect('library.'+op+':'+(seq+1)+':'+seq+row)
    ++seq
  }
  const reply=(history=all,offset=0,extra={})=>send({
    type:'history',seq,state:'found',rev,fingerprint:recordings[0].fingerprint,
    supported:true,total:history.length,offset,clip:history===chain?clip:null,
    rows:history.slice(offset,offset+20),...extra
  })
  const layouts=async name=>{
    for(const [width,height] of [[1280,800],[780,610],[490,560],[320,400]]) {
      await page.setViewportSize({width,height})
      await page.evaluate(()=>document.querySelector('#historyDialog .panel-body').scrollTop=0)
      const shot=await page.screenshot()
      const file=name+'-'+width+'.png'
      write(file,shot)
      report.shots[file]=hash(shot)
      const info=await page.evaluate(()=>{
        const items=document.querySelectorAll('#historyDialog, #historyDialog :is(.panel-body,button,li,dt,dd,p,summary,#historyRange)')
        const issues=[]
        let count=0
        for(const el of items) {
          if(!el.getClientRects().length) continue
          count++
          el.scrollIntoView({block:'center',inline:'nearest'})
          const box=el.getBoundingClientRect()
          if(box.left<-.5 || box.right>innerWidth+.5 || el.scrollWidth>el.clientWidth+1)
            issues.push(['width',el.id||el.tagName])
          if(el.matches('button:enabled,summary') &&
              !el.contains(document.elementFromPoint(box.x+box.width/2,box.y+box.height/2)))
            issues.push(['hit',el.id||el.className])
        }
        return {width:innerWidth,count,issues}
      })
      report.layouts.push({name,...info})
      assert.ok(info.width===width && info.count>=5)
      assert.deepEqual(info.issues,[])
    }
    await page.setViewportSize(normal)
  }

  report.phase='binding'
  await start(true)
  await buttons.first().click()
  await bind([...listed].reverse())
  assert.ok(!await visible('#historyDialog'))
  assert.match(await text('#searchNote'),/未更新/)
  grant=0
  await open()
  await reply([],0,{seq:seq-1})
  assert.match(await text('#historyStatus'),/正在读取/)
  await reply()
  assert.equal(await rows.count(),20)
  await reply([],0,{supported:false})
  assert.equal(await rows.count(),20)
  assert.match(await text(first),/9007199254740992.*9007199254740993/)
  assert.match(await text(first),/主流 31/)
  assert.match(await rows.nth(1).innerText(),/-9007199254740992/)
  assert.match(await rows.nth(2).innerText(),/-9007199254740993/)
  assert.doesNotMatch(await text('#historyRows'),/本段最新/)
  assert.match(await text('#historyDialog'),/机位.*球场.*未关联/)
  assert.match(await text('#historyDialog'),/只读/)
  assert.equal(await loc('.historyRestore').count(),0)
  await click('#historyDialog summary')
  await layouts('all')
  await click('#historyDialog summary')
  pass('readonly-verified-row-swapped-row-stale-duplicate-and-one-tick')

  report.phase='paging'
  await action('#historyOlder','older')
  await reply(all,20)
  assert.equal(await rows.count(),3)
  assert.match(await text(first),/恢复自.*10/)
  assert.doesNotMatch(await text(first),/已撤回|需对照前版/)
  assert.match(await rows.nth(1).innerText(),/已撤回/)
  assert.match(await rows.nth(1).innerText(),/沿用.*10/)
  assert.match(await rows.last().innerText(),/当时确认/)
  const versionButton=first+' .historyVersions'
  await action(versionButton,'versions',':0')
  await reply(chain)
  assert.equal(await rows.count(),20)
  assert.match(await text(first),/本段最新/)
  assert.equal(await loc('.historyVersions').count(),0)
  assert.doesNotMatch(await rows.last().innerText(),/已撤回/)
  report.unseenPriorHint=/待核\s*需对照前版/.test(await rows.last().locator('dd').first().innerText())
  await layouts('same')
  await action('#historyOlder','older')
  await reply(chain,20)
  assert.equal(await rows.count(),1)
  assert.doesNotMatch(await text(first),/本段最新|需对照前版/)
  assert.ok(await loc('#historyOlder').isDisabled())
  await action('#historyNewer','newer')
  await reply(chain)
  await action('#historyAll','all')
  await reply(all,20)
  assert.match(await text('#historyRange'),/21–23/)
  assert.ok(await focused(versionButton))
  await action('#historyNewer','newer')
  await reply()
  await press('Escape')
  assert.ok(await focused('#recordings li:first-child .historyButton'))
  assert.equal(await rows.count(),0)
  await expect()
  pass('recording-and-clip-pages-origins-recovery-withdrawal-focus-and-layouts')

  report.phase='states'
  await open()
  await reply([],0,{supported:false})
  assert.match(await text('#historyStatus'),/不支持/)
  await click('#historyBack')
  await open(1)
  await reply([],0,{fingerprint:recordings[1].fingerprint})
  assert.match(await text('#historyStatus'),/尚无|暂无|还没有/)
  await press('Escape')
  await open()
  const cancelled=seq
  await press('Escape')
  await open(1)
  await reply(all,0,{seq:cancelled})
  assert.equal(await rows.count(),0)
  await send({type:'history',seq,state:'failed',hint:'busy'})
  assert.match(await text('#historyStatus'),/忙/)
  await press('Escape')
  await expect()
  pass('old-archive-empty-close-in-flight-switch-and-late-reply')

  report.phase='reset'
  grant=0
  await open()
  const abandoned=seq
  await press('Escape')
  await click('#refresh')
  await expect('archive.status')
  await reply(all,0,{seq:abandoned})
  const snapshot=archive=>send({id:'fresh'+seq,ok:true,rev,result:{archive,recordings:2,readOnly:true}})
  await snapshot('1'.repeat(32))
  await send({type:'library',rows:recordings,offset:0,recordings:2,rev})
  grant=0
  await open()
  await reply(all,0,{seq:abandoned})
  assert.match(await text('#historyStatus'),/正在读取/)
  assert.equal(await rows.count(),0)
  await reply([base])
  assert.equal(await rows.count(),1)
  await press('Escape')
  await open()
  await press('Escape')
  await click('#refresh')
  await expect('archive.status')
  // A different archive cannot satisfy a refresh of this workspace.
  await snapshot('2'.repeat(32))
  await reply()
  assert.ok(!await visible('#catalog') && !await visible('#historyDialog'))
  assert.match(await text('#message'),/无法读取/)
  assert.equal(await rows.count(),0)
  await expect()
  pass('late-history-after-reset-and-rejected-archive-change')

  report.phase='validation'
  await start()
  const invalid=[
    {rev:rev-1},{fingerprint:recordings[1].fingerprint},{extra:0},{supported:false},{supported:'true'},
    {offset:20},{total:0},{total:2147483648},{clip},{rows:[base,base],total:2},
    {rows:[base,chain.at(-2)],total:2},{rows:[{...base,previous:9}],total:1},
    {rows:[{...base,version:1,origins:{...base.origins,court:1,shake:1}}],total:1}
  ]
  for(const change of [
    {cameraVersion:1},{courtVersion:0},{version:0},{version:1e12},{restore:3},{previous:10},
    {unknown:true},{observed:false},{answers:{...base.answers,court:'keep'}},
    {origins:{...base.origins,court:0}},{origins:{...base.origins,feet:9}},
    {origins:{...base.origins,shake:12}},{answers:{...base.answers,extra:'unknown'}}
  ]) invalid.push({rows:[{...base,...change}],total:1})
  for(const change of [
    {stream:32},{frames:1025},{frames:1},{startTicks:'-0'},{firstPts:'01'},{firstPts:'-9223372036854775808'},
    {stopTicks:'9223372036854775808'},{stopTicks:'600001'},{stopTicks:'299'},{startTicks:0},{file:''}
  ]) invalid.push({rows:[{...base,clip:{...clip,...change}}],total:1})
  for(const bad of invalid) {
    await click('#findVideos')
    await bind()
    await open()
    await reply(all,0,bad)
    assert.equal(await rows.count(),0)
    assert.match(await text('#historyStatus'),/无法|失败/)
    assert.ok(!await visible('#historyOlder'))
    await press('Escape')
  }
  report.invalid=invalid.length
  await click('#findVideos')
  await bind()
  await open()
  await reply()
  await action('#historyRows > li:nth-child(3) .historyVersions','versions',':2')
  await reply(chain,0,{clip:alternate})
  assert.equal(await rows.count(),0)
  assert.match(await text('#historyStatus'),/无法|失败/)
  await press('Escape')
  pass('reject-malformed-and-mismatched-clip')

  report.phase='transition'
  const reject=async()=>{
    assert.equal(await rows.count(),0)
    assert.match(await text('#historyStatus'),/无法/)
    await press('Escape')
  }
  // Each supplied page is possible on its own. Three known older records
  // cannot fit into one remaining slot in either direction.
  const one=(version,previous,part=clip,adjust=version%2===1)=>({
    ...base,version,previous,clip:part,observed:false,
    answers:{...base.answers,court:adjust?'adjust':'good',shake:'unknown'},
    origins:{...base.origins,court:version,shake:0}
  })
  const others=(n,top)=>Array.from({length:n},(_,i)=>one(top-i,0,{...clip,firstPts:String(top-i)}))
  const newer=Array.from({length:20},(_,i)=>one(32-i,31-i))
  const shared=Array.from({length:17},(_,i)=>one(24-i,i===16?4:23-i))
  const mixed=[...others(20,100),...shared,...others(3,7),one(4,0)]
  for(const [recording,filtered] of [
    [all,[...newer,one(12,0)]],
    [mixed,[...shared,one(4,3,clip,true),one(3,2,clip,false),one(2,0,clip,true)]]
  ]) {
    await click('#findVideos')
    await bind()
    await open()
    await reply(recording)
    await action('#historyOlder','older')
    await reply(recording,20)
    await action(versionButton,'versions',':0')
    await reply(filtered,0,{clip})
    await reject()
  }
  pass('reject-oversubscribed-hidden-pages-in-both-directions')
  for(const probe of ['tamper','omission','return','adjacent']) {
    await click('#findVideos')
    await bind()
    await open()
    await reply()
    if(probe==='adjacent') {
      await action('#historyOlder','older')
      await reply(all,20,{rows:[{...base,version:12,clip:last,observed:false,
        answers:{...base.answers,shake:'unknown'},origins:{...base.origins,court:12,shake:0}},...all.slice(21)]})
    } else {
      await action('#historyRows > li:nth-child(3) .historyVersions','versions',':2')
      if(probe==='tamper') await reply(chain,0,{rows:chain.slice(0,20).map((row,i)=>i ?
        row : {...row,answers:{...row.answers,feet:'good'},origins:{...row.origins,feet:row.version}})})
      if(probe==='omission') await reply(chain.slice(1),0,{clip})
      if(probe==='return') {
        await reply(chain)
        await action('#historyAll','all')
        await reply(all,0,{rows:all.slice(0,20).map((row,i)=>i ?
          row : {...row,answers:{...row.answers,court:'adjust'}})})
      }
    }
    await reject()
  }
  pass('reject-different-versions-in-overlapping-pages-and-return-binding')

  report.phase='links'
  for (const invalid of [
    {rows:[...newer.slice(0,19),one(13,1)],total:21},
    {rows:[...newer.slice(0,19),{...one(13,7),restore:6,
      origins:{...base.origins,court:6,shake:0}}],total:21}
  ]) {
    await click('#findVideos')
    await bind()
    await open()
    await reply(all,0,invalid)
    await reject()
  }
  for(const badPage of [[one(88,0)],[one(101,0)]]) {
    await click('#findVideos')
    await bind()
    await open()
    await reply([...others(20,100),...badPage])
    await action('#historyOlder','older')
    await reply([...others(20,100),...badPage],20)
    await reject()
  }
  pass('reject-broken-older-links-and-page-order')

  report.phase='revision-links'
  // Collect all verdicts before comparing them. Each probe starts from
  // its own verified recording page, including after an expected error.
  report.revisionCases=[]
  const check=async(name,expected,entries,total,filtered=null,skip=0)=>{
    await click('#findVideos')
    await bind()
    await open()
    for(let offset=0;offset<=skip;offset+=20) {
      if(offset) await action('#historyOlder','older')
      await reply(entries,offset,{total})
    }
    if(filtered) {
      assert.equal(await rows.count(),20)
      await action(versionButton,'versions',':0')
      await reply(filtered.rows,0,{clip,total:filtered.total})
      if(filtered.next) {
        await action('#historyOlder','older')
        await reply(filtered.rows,20,{clip,total:filtered.total})
      }
    }
    const count=await rows.count()
    if (!count) assert.match(await text('#historyStatus'),/无法/)
    else assert.equal(count,filtered ? Math.min(20,filtered.total-(filtered.next?20:0)) : 20)
    report.revisionCases.push({name,expected,accepted:count>0})
    await press('Escape')
    await expect()
  }
  const fill=value=>({court:value,feet:value,far:value,shake:value})
  const inherited={...one(101,70),answers:fill('good'),origins:fill(70)}
  const emptyRestore={...one(101,70),restore:2,answers:fill('unknown'),origins:fill(0)}
  await check('all-inherited',false,[inherited,...others(19,99)],21)
  await check('one-edited',true,[{...inherited,origins:{...fill(70),court:101}},...others(19,99)],21)
  await check('restore-empty-first',false,[emptyRestore,...others(19,99)],22)
  const withdrawn=[...others(19,24),{...emptyRestore,version:5,previous:4,restore:3}]
  await check('empty-without-earlier-slot',false,withdrawn,22)
  await check('withdrawn-after-first',true,withdrawn,23)
  const restored=(version,source)=>({...one(version,version-1),restore:source,
    origins:{...fill(0),court:source}})
  const early=[...others(18,40),restored(22,2)]
  await check('restore-before-first',false,[...early,one(21,0)],21)
  await check('restore-older',true,[...early,one(21,2)],21)
  const skipped=[...others(18,41),restored(23,3)]
  await check('skipped-predecessor',false,[...skipped,one(22,2)],22)
  await check('prior-known',true,[...skipped,one(22,3)],22)

  const split=[one(150,90),one(149,70,alternate),...others(18,148)]
  const select=rows=>({rows,total:rows.length})
  await check('visible-and-hidden-owners',true,split,22,select([split[0],one(90,0,clip,true)]))
  for (const end of [70,60]) {
    const filtered=select([split[0],one(90,end,clip,true),one(end,0)])
    await check(end===70?'wrong-owner':'no-slot',false,split,22,filtered)
  }
  const top=Array.from({length:20},(_,i)=>one(200-i,i===19?100:199-i))
  const anchor=[...top,...others(20,180),one(100,0),...others(19,99)]
  await check('adjacent-with-outside-anchor',true,anchor,60,{rows:top,total:21},40)
  await check('extra-before-anchor',false,anchor,60,{rows:top,total:22},40)
  await check('wrong-seam',false,anchor,60,{rows:[...top.slice(0,-1),one(181,90)],total:21},40)
  await check('opposite-seam',true,anchor,60,{rows:[...top,one(100,0)],total:21,next:true})

  report.phase='clock'
  await click('#findVideos')
  await bind()
  await open()
  const maximum=String((1n<<63n)-1n)
  await reply([{...base,clip:{...clip,startTicks:String(BigInt(maximum)-600000n),
    stopTicks:maximum,firstPts:'0'}}])
  assert.match(await text(first),/42700796466:55:12\.930/)
  await press('Escape')
  pass('maximum-int64-clip-milliseconds')

  report.phase='drafts'
  await start()
  await loc('.infoButton').first().click()
  await bind()
  await loc('#editGoal').fill('保留资料草稿')
  await click('#infoCheck')
  await click('#infoSave')
  await expect('library.annotate:'+(++seq)+':'+grant+':0:0:::'+Buffer.from('保留资料草稿').toString('base64'))
  await send({type:'catalog',seq,state:'failed',hint:'stale'})
  await click('#infoBack')
  const inspect=async reopen=>{
    await loc('.inspectButton').first().click()
    await bind()
    const inspection=++seq
    await expect('library.inspect:'+seq+':'+grant+':0')
    await send({type:'source',seq,state:'inspected',rev,recordings:2,fingerprint:recordings[0].fingerprint,
      mode:'reference',codec:'hevc',width:1280,height:720,rotation:'0',frames:300,stream:0,durationMs:10000})
    await click(reopen?'#qualitySaved button':'#sampleOpen')
    const sample=++seq
    await expect('library.sample:'+seq+':'+inspection+':0')
    await send({type:'sample',seq,state:'ready',...clip,url:origin+'sample/'+'0'.repeat(32)+'.mp4'})
    await page.evaluate(()=>window.fakeFrame(performance.now(),{mediaTime:0}))
    await expect('library.frame:'+seq+':1:0')
    await send({type:'sample',seq,state:'frame',serial:1,ticks:0,stream:0,pts:clip.firstPts})
    await click('#qualityOpen')
    if(reopen) {
      assert.match(await text('#qualityRestoreNote'),/全场 · 需要调整/)
      assert.ok(await loc('[name="quality-court"][value="unknown"]').isChecked())
      await click('#qualityRestore')
      assert.deepEqual(await loc('#qualityBody input[type=radio]:checked').evaluateAll(list=>list.map(i=>i.value)),
        ['adjust','unknown','unknown','unknown'])
      assert.equal(await text('[data-result="court"]'),'待确认')
    } else await click('[name="quality-court"][value="adjust"]')
    await click('#sourceBack')
    await click('#qualityKeep')
    await expect('library.release:'+sample,'library.dismiss:'+inspection)
  }
  await inspect(false)
  await open()
  await reply([base])
  assert.doesNotMatch(await text('#historyDialog'),/保留资料草稿|需要调整/)
  await press('Escape')
  assert.ok(await visible('#draftHint') && await visible('#qualityHint'))
  assert.equal(await page.evaluate(()=>document.documentElement.dataset.qualityDirty),'true')
  assert.equal(await loc('video').count(),0)
  await open()
  await send({type:'history',seq,state:'failed',hint:'timeout'})
  await reply()
  assert.match(await text('#historyStatus'),/超时/)
  assert.equal(await rows.count(),0)
  await click('#historyBack')
  assert.ok(await visible('#draftHint') && await visible('#qualityHint'))
  await inspect(true)
  await loc('.infoButton').first().click()
  assert.match(await text('#infoCompare'),/保留资料草稿/)
  await press('Escape')
  assert.equal(await loc('#editGoal').inputValue(),'保留资料草稿')
  assert.equal(await loc('#editOpponent').inputValue(),'')
  assert.equal(await loc('#editSession').inputValue(),'')
  assert.ok(await page.evaluate(()=>!localStorage.length && !sessionStorage.length))
  await expect()
  pass('independent-annotations-and-quality-drafts-after-sample-and-timeout')
  report.phase='revision-verdicts'
  assert.deepEqual(report.revisionCases.filter(item=>item.expected!==item.accepted),[])
  assert.ok(report.unseenPriorHint)
  pass('revision-ownership-adjacency-and-unseen-prior-hint')

  report.phase='restore'
  await page.goto(origin)
  await expect('archive.status')
  await send({id:'write',ok:true,rev:30,result:{archive:'1'.repeat(32),recordings:2,readOnly:false}})
  await send({type:'library',rows:recordings,offset:0,recordings:2,rev:30})
  await expect('ui.ready')
  await buttons.first().click()
  await expect('library.find:1:0:::')
  await send({type:'catalog',seq:1,state:'found',rev:30,offset:0,recordings:2,matched:2,rows:listed})
  await expect('library.history:2:1:0')
  seq=2
  await reply(chain,0,{clip:null,rev:30})
  const second='#historyRows > li:nth-child(2) .historyRestore'
  assert.ok(await visible(second))
  const old=await loc(second).elementHandle()
  await action(versionButton,'versions',':0')
  await reply(chain,0,{rev:30})
  await old.evaluate(b=>b.click())
  await expect()
  assert.ok(!await visible(first+' .historyRestore'))
  await layouts('restore')
  await loc(second).focus()
  await press('Enter')
  await expect('quality.restore:1:3:1')
  assert.equal(await page.evaluate(()=>document.documentElement.dataset.qualityRequest),'quality.restore:1:3:1')
  assert.ok(await visible('#qualityProgress'))
  await loc(second).evaluate(b=>b.click())
  await loc('#historyBack').evaluate(b=>b.click())
  await expect()
  await send({type:'quality',seq:1,state:'cancelled',pending:false,rev:30,version:0,generation:0,hint:''})
  assert.ok(await focused(second))
  await action('#historyOlder','older')
  await reply(chain,20,{rev:30})
  await click(first+' .historyRestore')
  await expect('quality.restore:2:4:0')
  await send({type:'quality',seq:2,state:'saved',pending:false,rev:31,version:31,generation:0,hint:''})
  await expect('library.find:5:0:::')
  await send({type:'catalog',seq:5,state:'found',rev:31,offset:0,recordings:2,matched:2,rows:listed})
  assert.ok(!await visible('#historyDialog') && await focused('#qualityNotice'))
  assert.match(await text('#qualityNotice'),/恢复.*31/)
  await expect()
  pass('restore-page-binding-replay-modal-cancel-focus-and-new-revision')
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
    args:['--disable-background-networking','--disable-component-update','--disable-sync','--disable-extensions','--mute-audio','--no-proxy-server','--host-resolver-rules=MAP * ~NOTFOUND']})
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
      // One synthetic frame callback permits a real draft in the page without loading media.
      Object.defineProperties(HTMLVideoElement.prototype,{
        src:{set(_){}},
        requestVideoFrameCallback:{value:cb=>{ window.fakeFrame=cb; return 1 }},
        cancelVideoFrameCallback:{value:()=>{ window.fakeFrame=null }}
      })
    })
    p.setDefaultTimeout(4000)
    try {
      await exercise(p)
      assert.deepEqual(report.errors,[])
      assert.deepEqual(inputs(),report.inputs)
    } catch(error) {
      write('failure.png',await p.screenshot())
      write('failure.txt',String(error.stack))
      throw error
    } finally { await c.close() }
  } finally { await browser.close() }
  assert.deepEqual(report.errors,[])
  assert.deepEqual(inputs(),report.inputs)
  report.passed=true
  report.phase='complete'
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

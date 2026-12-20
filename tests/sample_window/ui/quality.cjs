'use strict'
// 109B3c manual quality UI state tests. Isolated renderer with a synthetic WebView message transport.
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
const area = path.join(root,'.local','142-ui')
const write = (name,data)=>fs.writeFileSync(path.join(folder,name),data,{flag:'wx'})
const blank = {session:'',opponent:'',goal:''}
const labels = {session:'周六晚双打',opponent:'小周 / 小林',goal:'接杀后回中'}
// Same basename, same short digest, same size. Only the full content key differs.
const rows=[1,2,3].map(n=>({
  name:'周六双打 & 训练 08.mp4',size:4096,mode:n===1?'managed':'reference',
  fingerprint:'aabbcc'+String(n).repeat(52)+'ddeeff'
}))
const archive='1'.repeat(32)
const full={startTicks:'60000',stopTicks:'660000',firstPts:'9007199254740992',frames:300}
const tail={startTicks:'1799981',stopTicks:'1800000',firstPts:'9007199256480973',frames:1}
const names=['court','feet','far','shake']
const empty=['unknown','unknown','unknown','unknown']
const screen={width:1280,height:800}
const narrow={width:320,height:400}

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
  let seq,grant,rev,record,inspection,session,stream,piece
  const state=async value=>assert.equal(await field('samplePanel').getAttribute('data-state'),value)
  const visible=id=>field(id).isVisible()
  const focus=()=>page.evaluate(()=>document.activeElement.id)
  const dirty=async wanted=>assert.equal(await page.evaluate(
    ()=>document.documentElement.dataset.qualityDirty),String(wanted))
  const group=name=>page.locator('fieldset[data-quality="'+name+'"]')
  const radio=(name,value)=>group(name).locator('input[type=radio][name="quality-'+name+'"][value="'+value+'"]')
  const result=name=>group(name).locator('[data-result]').textContent()
  const choose=(name,value)=>radio(name,value).check()
  const undo=name=>group(name).locator('[data-undo]').click()
  const withdraw=name=>group(name).locator('[data-withdraw]').click()
  const request=()=>page.evaluate(()=>document.documentElement.dataset.qualityRequest)
  const handoff=()=>page.evaluate(()=>document.documentElement.dataset.qualityHandoff)
  const values=async expected=>{
    const actual=await page.evaluate(keys=>keys.map(name=>{
      const inputs=[...document.querySelectorAll('[data-quality="'+name+'"] input[type=radio]:checked')]
      return inputs.length===1?inputs[0].value:null
    }),names)
    assert.deepEqual(actual,expected)
  }
  const readyToShake=async value=>{
    assert.equal(await field('qualityMotion').isEnabled(),value)
    if(!value){
      assert.ok(!await field('qualityMotion').isChecked())
      assert.ok(await radio('shake','good').isDisabled() && await radio('shake','adjust').isDisabled())
    }
  }
  const toggleBody=async show=>{
    if(await visible('qualityBody')!==show) await click('qualityOpen')
    assert.equal(await visible('qualityBody'),show)
  }
  const rowButton=(i,kind='inspect')=>page.locator('#recordings li').nth(i).locator('.'+kind+'Button')
  const sample=(state,data={},id=session)=>send({type:'sample',seq:id,state,...data})
  const present=sec=>page.evaluate(t=>window.present(t),sec)
  const at=async ticks=>{
    const command=(await commands()).at(-1)
    const serial=Number(command.split(':')[2])
    assert.ok(Number.isSafeInteger(serial) && serial>0)
    await latest('library.frame:'+session+':'+serial+':'+ticks)
    const pts=String(BigInt(piece.firstPts)+BigInt(ticks/2))
    await sample('frame',{serial,ticks,pts,stream})
    assert.equal(await text('samplePts'),pts)
  }
  const clear=async()=>{
    assert.equal(await field('sampleVideo').count(),0)
    assert.equal(await text('samplePts'),'')
    assert.equal(await text('sampleInterval'),'')
    assert.ok(await page.evaluate(()=>window.players.every(v=>!v.isConnected && v.paused && !v.src && v.flushed)))
  }
  const snapshot=async(readOnly=false)=>{
    grant=0
    await latest('archive.status')
    await send({id:'test'+rev,ok:true,rev,result:{archive,recordings:rows.length,readOnly}})
    await send({type:'privacy',enabled:true,generation:rev,canRelax:!readOnly,pending:false,saved:true,notice:'ready'})
    await send({type:'library',rows,offset:0,recordings:rows.length,rev})
    assert.equal(await page.locator('#recordings li').count(),rows.length)
  }
  const found=async(filters='::')=>{
    grant=++seq
    await latest('library.find:'+grant+':0:'+filters)
    await send({type:'catalog',state:'found',seq:grant,offset:0,recordings:rows.length,
      matched:rows.length,rows:rows.map(r=>({...r,version:7,labels,prior:blank})),rev})
  }
  const audit=async()=>{
    const writes=(await commands()).filter(command=>!(/^(archive\.status|ui\.ready|library\.(find|sample|inspect|frame|release|dismiss):[a-zA-Z0-9=+/:]+)$/.test(command)))
    const operations=writes.map(cmd=>cmd.split(':')[0])
    const expected={
      'independent-drafts':['library.annotate'],reconnect:['library.locate','library.relink'],
      preview:['quality.preview','quality.cancel','quality.preview'],
      late:['quality.preview','quality.preview'],
      pending:['quality.lookup','quality.conflict','quality.lookup','quality.conflict',
        'quality.lookup','quality.received','quality.lookup'],
      lost:['quality.preview','quality.lookup','quality.lookup'],
      readback:['quality.lookup','quality.conflict','quality.lookup','quality.lookup'],
      contradictions:['quality.lookup','quality.lookup','quality.received','quality.lookup']
    }
    assert.deepEqual(operations,expected[report.phase] ?? [])
  }
  const begin=async(phase,readOnly=false)=>{
    if(report.phase) await audit()
    report.phase=phase
    seq=0
    rev=8
    await page.setViewportSize(screen)
    await page.goto(origin)
    await snapshot(readOnly)
    assert.ok(!await visible('qualityHint') && !await visible('quality'))
    await dirty(false)
  }
  const inspect=async(index=0,channel=1)=>{
    record=rows[index]
    stream=channel
    await rowButton(index).click()
    if(!grant) await found((await field('findSession').inputValue()?Buffer.from(labels.session).toString('base64'):'')+'::')
    inspection=++seq
    await latest('library.inspect:'+inspection+':'+grant+':'+index)
    assert.ok(!await visible('quality'))
    await send({type:'source',state:'inspected',seq:inspection,rev,recordings:rows.length,
      fingerprint:record.fingerprint,mode:record.mode,codec:'hevc',width:1920,height:1080,rotation:'90',
      frames:900,stream,durationMs:30000})
    await state('idle')
    assert.ok(!await visible('quality'))
  }
  const open=async(interval=full,position='1.010')=>{
    piece=interval
    if(position!=='end') await field('sampleStart').fill(position)
    await click(position==='end'?'sampleEnd':'sampleOpen')
    session=++seq
    const ms=position==='end'?'end':Math.round(Number(position)*1000)
    await latest('library.sample:'+session+':'+inspection+':'+ms)
    await sample('preparing')
    await state('preparing')
    assert.ok(!await visible('quality') || await field('qualityConfirm').isDisabled())
    await sample('ready',{stream,...interval,url:origin+'sample/'+session.toString(16).padStart(32,'0')+'.mp4'})
    await state('loading')
    await present(0)
    await latest('library.frame:'+session+':1:0')
    assert.ok(!await visible('quality') || await field('qualityConfirm').isDisabled())
  }
  const video=async(...args)=>{
    await open(...args)
    await at(0)
    await state('ready')
    assert.ok(await visible('quality') && await visible('qualityOpen'))
    await toggleBody(true)
    assert.ok((await text('qualityContext')).includes(record.name))
    assert.match(await text('qualityContext'),/aabbcc.*ddeeff/)
  }
  const close=async()=>{
    await click('sampleClose')
    await latest('library.release:'+session)
    await clear()
    await sample('closed')
    await state('idle')
  }
  const leave=async(id='qualityKeep')=>{
    await click('sourceBack')
    assert.ok(await visible('qualityLeave'))
    await click(id)
    assert.ok(!await visible('qualityLeave') && !await visible('sourceDialog'))
    await latest('library.dismiss:'+inspection)
    await clear()
  }
  const play=async()=>{
    await click('samplePlay')
    await field('sampleVideo').evaluate(v=>v.scrollIntoView({block:'center'}))
    assert.ok(await field('sampleVideo').evaluate(v=>{
      const r=v.getBoundingClientRect()
      return !v.paused && document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)===v
    }))
  }
  const watch=async()=>{
    await play()
    await present(.5)
    await present(1)
    await click('samplePlay')
    await at(120000)
    await toggleBody(true)
    await readyToShake(true)
    assert.ok(await radio('shake','good').isDisabled() && await radio('shake','adjust').isDisabled())
    await field('qualityMotion').check()
    assert.ok(await radio('shake','good').isEnabled() && await radio('shake','adjust').isEnabled())
  }
  const layout=async kind=>{
    for(const [width,height] of [[1280,800],[932,702],[850,600],[841,600],[390,650],[320,400]]){
      await page.setViewportSize({width,height})
      const observed=await page.evaluate(()=>{
        const root=document.querySelector('#qualityLeave[open]') || document.querySelector('#quality')
        const errors=[]
        let count=0, visibleAlongside=0
        for(const element of [root,...root.querySelectorAll('button,fieldset,label,input,p,legend,span')]){
          if(!element.getClientRects().length) continue
          const key=element.id || element.name || element.tagName
          element.scrollIntoView({block:'nearest'})
          const r=element.getBoundingClientRect()
          if(r.left<-.5 || r.right>innerWidth+.5 || (element.clientWidth && element.scrollWidth>element.clientWidth+1))
            errors.push([key,'width'])
          if(!element.matches('input,button') || element.disabled) continue
          count++
          const hit=document.elementFromPoint(r.left+r.width/2,r.top+r.height/2)
          if(!hit || (!element.contains(hit) && !(hit.closest('label')?.control===element))) errors.push([key,'hit'])
          const video=document.getElementById('sampleVideo')
          if(!video || root.id!=='quality' || innerWidth<850 || innerHeight<600) continue
          const vr=video.getBoundingClientRect()
          const points=[[.5,.5],[.06,.06],[.94,.06],[.06,.94],[.94,.94]]
          if(vr.width<128 || vr.height<72 || vr.right>root.getBoundingClientRect().left ||
              !points.every(([x,y])=>document.elementFromPoint(vr.left+x*vr.width,vr.top+y*vr.height)===video))
            errors.push([key,'video'])
          else visibleAlongside++
        }
        return {count,visibleAlongside,width:innerWidth,overflow:document.documentElement.scrollWidth>innerWidth,errors}
      })
      report.layouts.push({kind,...observed})
      const file=kind+'-'+width+'.png'
      const bytes=await page.screenshot()
      write(file,bytes)
      report.shots[file]=hash(bytes)
      assert.ok(observed.count>0 && observed.width===width && !observed.overflow)
      assert.deepEqual(observed.errors,[])
      const wide=width>=850 && height>=600 && !['leave','expired'].includes(kind)
      assert.equal(observed.visibleAlongside,wide?observed.count:0)
    }
    await page.setViewportSize(screen)
  }

  await begin('initial')
  await inspect()
  await press('Tab')
  assert.equal(await focus(),'sampleStart')
  await open()
  assert.ok(!await visible('qualityOpen') && !await visible('qualityBody'))
  await sample('frame',{stream,serial:1,ticks:0,pts:full.firstPts},session-1)
  assert.ok(!await visible('qualityOpen'))
  await at(0)
  assert.ok(await visible('qualityOpen') && !await visible('qualityBody'))
  await field('qualityOpen').focus()
  await press('Enter')
  assert.ok(await visible('qualityBody'))
  assert.match(await text('qualityInterval'),/00:00:01\.000.*00:00:11\.000/)
  await values(empty)
  await readyToShake(false)
  for(const name of names){
    assert.equal(await group(name).count(),1)
    for(const value of ['good','adjust','unknown']){
      assert.ok(await radio(name,value).evaluate(r=>r.labels.length && r.labels[0].textContent.trim().length))
    }
    assert.ok(await group(name).locator('[data-undo]').isDisabled())
    assert.match(await result(name),/待核/)
  }
  assert.ok(await field('qualityConfirm').isDisabled())
  await field('qualityConfirm').evaluate(btn=>btn.click())
  await dirty(false)
  await layout('empty')
  await field('qualityReturn').focus()
  await press('Enter')
  assert.ok(!await visible('qualityBody'))
  await press('Escape')
  assert.ok(!await visible('qualityLeave') && !await visible('sourceDialog'))
  assert.ok(await rowButton(0).evaluate(b=>b===document.activeElement))
  pass('first-frame-only-unknown-no-draft-keyboard')

  await begin('malformed')
  await inspect()
  await open()
  await sample('frame',{stream,serial:1,ticks:0,pts:String(BigInt(piece.firstPts)+1n)})
  await latest('library.release:'+session)
  await clear()
  await sample('closed')
  await state('failed')
  assert.ok(!await visible('quality'))
  await dirty(false)
  pass('incorrect-pts-does-not-grant-access')

  await begin('edit')
  await inspect()
  await video()
  const before=await commands()
  await radio('court','unknown').focus()
  await press('ArrowRight')
  await values(['good','unknown','unknown','unknown'])
  await dirty(true)
  await choose('feet','adjust')
  await choose('far','good')
  await choose('feet','good')
  await choose('far','adjust')
  await choose('feet','unknown')
  await undo('feet')
  await values(['good','good','adjust','unknown'])
  await undo('feet')
  await values(['good','adjust','adjust','unknown'])
  assert.match(await text('qualityAdvice'),/重拍/)
  assert.match(await text('qualityAdvice'),/片段|回看/)
  assert.match(await text('qualityAdvice'),/笔记/)
  const summary=await text('qualitySummary')
  for(const part of ['全场','脚底','远端','抖动','看得清','需要调整','待核']) assert.ok(summary.includes(part),part)
  assert.doesNotMatch(summary,/空场|无人|合格|%/)
  await click('qualityConfirm')
  await dirty(true)
  for(const key of ['court','feet','far']) assert.match(await result(key),/已核对|已确认/)
  assert.match(await result('shake'),/待核/)
  assert.match(await text('qualityStatus'),/未保存/)
  await choose('feet','good')
  assert.doesNotMatch(await result('feet'),/已核对|已确认/)
  assert.match(await result('court'),/已核对|已确认/)
  await undo('feet')
  assert.match(await result('feet'),/已核对|已确认/)
  await values(['good','adjust','adjust','unknown'])
  assert.deepEqual(await commands(),before)
  await layout('partial')
  await field('qualityDiscard').focus()
  await press('Enter')
  assert.ok(await visible('qualityLeave') && !await visible('qualityKeep'))
  await press('Escape')
  assert.equal(await focus(),'qualityDiscard')
  await values(['good','adjust','adjust','unknown'])
  await press('Escape')
  assert.ok(await visible('qualityLeave') && await visible('qualityKeep'))
  await layout('leave')
  await click('qualityStay')
  await dirty(true)
  assert.ok(await visible('sourceDialog') && !await visible('qualityLeave'))
  await leave()
  assert.ok(await visible('qualityHint'))
  assert.match(await text('qualityHint'),/1/)
  await dirty(true)
  await inspect()
  await video()
  assert.ok(await visible('qualityRestore'))
  assert.ok(await radio('court','good').isDisabled() && await field('qualityConfirm').isDisabled())
  await click('qualityRestore')
  await values(['good','adjust','adjust','unknown'])
  for(const key of ['court','feet','far']){
    assert.doesNotMatch(await result(key),/已核对|已确认/)
    assert.ok(await group(key).locator('[data-undo]').isDisabled())
  }
  await click('qualityDiscard')
  await click('qualityDrop')
  await dirty(false)
  assert.ok(await visible('sourceDialog'))
  await click('sourceBack')
  assert.ok(!await visible('qualityLeave') && !await visible('qualityHint'))
  pass('interleaved-undo-partial-confirm-keep-explicit-restore-discard')

  await begin('identity')
  await inspect(1)
  await video()
  await watch()
  await choose('shake','adjust')
  await choose('feet','adjust')
  await click('qualityConfirm')
  await close()
  await dirty(true)
  const firstSession=session
  for(const changes of [
    {firstPts:String(BigInt(full.firstPts)+1n)}, {startTicks:'60001',stopTicks:'660001'}, {frames:299}
  ]){
    await video({...full,...changes})
    await page.evaluate(()=>window.stale())
    await sample('failed',{hint:'stale'},firstSession)
    await sample('frame',{serial:2,ticks:0,stream,pts:full.firstPts},firstSession)
    await state('ready')
    await values(empty)
    assert.ok(!await visible('qualityRestore'))
    await readyToShake(false)
    await close()
  }
  await video(tail,'end')
  assert.match(await text('qualityInterval'),/末帧|不足|片尾/)
  assert.ok(!await visible('qualityRestore'))
  await values(empty)
  await play()
  await present(0)
  await present(0)
  await field('sampleVideo').evaluate(v=>v.dispatchEvent(new Event('ended')))
  await readyToShake(false)
  await choose('court','adjust')
  await leave()
  assert.match(await text('qualityHint'),/2/)
  await inspect(2)
  await video()
  assert.ok(!await visible('qualityRestore'))
  await values(empty)
  await click('sourceBack')
  await inspect(1,2)
  await video()
  assert.ok(!await visible('qualityRestore'))
  await values(empty)
  await click('sourceBack')
  await inspect(1)
  await video()
  assert.ok(await visible('qualityRestore'))
  assert.match(await text('qualityRestoreNote'),/抖动/)
  await click('qualityRestore')
  await values(['unknown','adjust','unknown','unknown'])
  await readyToShake(false)
  await click('qualityConfirm')
  assert.match(await result('feet'),/已核对|已确认/)
  assert.doesNotMatch(await result('shake'),/已核对|已确认/)
  assert.ok(await group('shake').locator('[data-undo]').isDisabled())
  await leave('qualityDrop')
  await dirty(true)
  assert.match(await text('qualityHint'),/1/)
  await inspect(1)
  await video(tail,'end')
  await click('qualityRestore')
  await values(['adjust','unknown','unknown','unknown'])
  await leave('qualityDrop')
  await dirty(false)
  pass('full-key-precision-two-drafts-single-frame-no-inherited-shake')

  await begin('revisit-motion')
  await inspect()
  await video()
  await watch()
  await choose('shake','adjust')
  await click('qualityConfirm')
  await leave()
  await inspect()
  await video()
  await click('qualityRestore')
  await values(empty)
  await watch()
  await choose('shake','good')
  await undo('shake')
  await values(empty)
  await dirty(true)
  assert.match(await text('qualityRestoreNote'),/有抖动/)
  assert.ok(await field('qualityConfirm').isDisabled())
  await choose('shake','good')
  await choose('shake','unknown')
  await field('qualityMotion').uncheck()
  assert.ok(await group('shake').locator('[data-undo]').isDisabled())
  await field('qualityMotion').check()
  await undo('shake')
  await values(['unknown','unknown','unknown','good'])
  await undo('shake')
  await values(empty)
  await dirty(true)
  await leave()
  await inspect()
  await video()
  assert.ok(await visible('qualityRestore'))
  assert.match(await text('qualityRestoreNote'),/有抖动/)
  await leave('qualityDrop')
  await dirty(false)
  pass('restore-shake-reference-after-undo')

  await begin('motion')
  await inspect()
  await video()
  await readyToShake(false)
  await play()
  await present(0)
  await present(0)
  await readyToShake(false)
  await click('samplePlay')
  await at(0)
  await play()
  await present(.5)
  await present(.8)
  await click('samplePlay')
  await at(96000)
  await readyToShake(true)
  assert.ok(await radio('shake','good').isDisabled())
  await field('qualityMotion').check()
  await choose('shake','good')
  await click('qualityConfirm')
  assert.match(await result('shake'),/已核对|已确认/)
  await field('qualityMotion').uncheck()
  assert.ok(await radio('shake','good').isDisabled() && await radio('shake','adjust').isDisabled())
  assert.doesNotMatch(await result('shake'),/已核对|已确认/)
  await group('shake').locator('[data-undo]').evaluate(b=>b.click())
  await field('qualityConfirm').evaluate(b=>b.click())
  assert.doesNotMatch(await result('shake'),/已核对|已确认/)
  pass('held-frame-resume-human-attestation-revoked')

  await begin('seek')
  await inspect()
  await video()
  await field('sampleSeek').focus()
  await press('End')
  await page.evaluate(()=>window.seekDone())
  await present(9.96666667)
  await at(1196000)
  await readyToShake(false)
  await play()
  await present(0)
  await readyToShake(false)
  await field('sampleVideo').evaluate(v=>v.dispatchEvent(new Event('ended')))
  await readyToShake(false)
  pass('jump-to-end-then-replay-zero-not-continuous')

  await begin('obscured')
  await inspect()
  await video()
  await choose('far','adjust')
  await play()
  await click('sourceBack')
  assert.ok(await visible('qualityLeave'))
  // Even an unexpected resume while the question covers the video cannot qualify.
  await field('sampleVideo').evaluate(v=>v.play())
  await present(.2)
  await present(.5)
  await click('qualityStay')
  await readyToShake(false)
  await field('sampleVideo').evaluate(v=>v.pause())
  await page.setViewportSize(narrow)
  await field('qualityDiscard').evaluate(e=>e.scrollIntoView({block:'end'}))
  assert.ok(await field('sampleVideo').evaluate(v=>v.getBoundingClientRect().bottom<=0))
  await field('sampleVideo').evaluate(v=>v.play())
  await present(.8)
  await present(1)
  await readyToShake(false)
  await page.evaluate(()=>{
    Object.defineProperty(document,'hidden',{value:true,configurable:true})
    document.dispatchEvent(new Event('visibilitychange'))
  })
  await latest('library.release:'+session)
  await clear()
  await sample('closed')
  await dirty(true)
  await sample('frame',{stream,ticks:0,serial:1,pts:full.firstPts})
  await state('idle')
  await clear()
  pass('dialog-occlusion-320-scroll-hidden-release')

  await begin('expired-read-only',true)
  await inspect(1)
  await video()
  assert.match(await text('qualityStatus'),/只读/)
  await choose('far','adjust')
  await click('qualityConfirm')
  assert.ok(!await visible('qualityPreview'))
  await layout('readonly')
  await sample('failed',{hint:'expired'})
  await clear()
  await state('failed')
  assert.match(await text('qualityStatus'),/关闭|过期|失效/)
  assert.ok(await field('qualityConfirm').isDisabled() && await radio('feet','adjust').isDisabled())
  await dirty(true)
  await layout('expired')
  assert.equal(await page.locator('#qualitySaved button').count(),1)
  await field('sampleStart').fill('20')
  await page.locator('#qualitySaved button').click()
  const old=session
  session=++seq
  await latest('library.sample:'+session+':'+inspection+':1010')
  await sample('ready',{stream,...full,url:origin+'sample/'+'d'.repeat(32)+'.mp4'})
  await present(0)
  await sample('frame',{stream,ticks:0,serial:1,pts:full.firstPts},old)
  assert.ok(!await visible('quality'))
  await at(0)
  await toggleBody(true)
  await click('qualityRestore')
  await values(['unknown','unknown','adjust','unknown'])
  await sample('failed',{hint:'stale'})
  await clear()
  await leave()
  await click('refresh')
  ++rev
  await snapshot(true)
  await dirty(true)
  await inspect(1)
  await video()
  await click('qualityRestore')
  assert.match(await result('far'),/待确认/)
  await values(['unknown','unknown','adjust','unknown'])
  assert.ok(!(await commands()).some(cmd=>/^library\.(?:annotate|relink|locate|import):/.test(cmd)))
  pass('read-only-expiry-reopen-stale-writer-refresh')

  await begin('reconnect')
  await inspect(1)
  await video()
  await choose('feet','adjust')
  await sample('failed',{hint:'missing'})
  await clear()
  await leave()
  await rowButton(1,'source').click()
  await click('sourceLocate')
  const pick=++seq
  await latest('library.locate:'+pick+':'+grant+':1')
  const {fingerprint,size}=record
  await send({type:'source',seq:pick,state:'selected',name:'本机同片.mp4',fingerprint,size})
  await click('sourceConfirm')
  await latest('library.relink:'+(++seq)+':'+pick)
  await send({type:'source',seq,state:'relinked',fingerprint,rev:++rev,recordings:rows.length})
  await found()
  await inspect(1)
  await video()
  assert.ok(await visible('qualityRestore'))
  await click('qualityRestore')
  await values(['unknown','adjust','unknown','unknown'])
  await leave('qualityDrop')
  await dirty(false)
  pass('missing-relink-resolves-only-matching-draft')

  await begin('independent-drafts')
  await field('findSession').fill(labels.session)
  await click('findVideos')
  await found(Buffer.from(labels.session).toString('base64')+'::')
  await rowButton(0,'info').click()
  const original='临时练习目标'
  await field('editGoal').fill(original)
  await click('infoCheck')
  await click('infoSave')
  ++seq
  assert.ok((await commands()).at(-1).startsWith('library.annotate:'+seq+':'+grant+':0:7:'))
  await send({type:'catalog',seq,state:'failed',hint:'conflict'})
  await click('infoBack')
  grant=0
  assert.ok(await visible('draftHint'))
  await dirty(false)
  await inspect()
  await video()
  await choose('court','adjust')
  await click('qualityConfirm')
  await leave('qualityDrop')
  assert.equal(await field('findSession').inputValue(),labels.session)
  assert.ok(!await visible('qualityHint') && await visible('draftHint'))
  await rowButton(0,'info').click()
  await click('infoBack')
  assert.equal(await field('editGoal').inputValue(),original)
  pass('separate-recording-notes-and-search')

  await begin('dialog-race')
  await inspect()
  await video()
  await choose('court','good')
  await click('sourceBack')
  await sample('failed',{hint:'expired'})
  await clear()
  assert.ok(await visible('qualityLeave'))
  await click('qualityStay')
  await dirty(true)
  assert.ok(await field('qualityConfirm').isDisabled())
  await field('qualityConfirm').evaluate(b=>b.click())
  assert.doesNotMatch(await result('court'),/已核对/)
  await leave()
  await dirty(true)
  pass('expire-during-exit-keeps-text-no-confirmation')

  await begin('memory-only')
  await inspect()
  await video()
  await values(empty)
  assert.ok(!await visible('qualityRestore'))
  assert.ok(await page.evaluate(()=>!localStorage.length && !sessionStorage.length))
  await dirty(false)
  await audit()
  pass('reload-no-stored-drafts')

  // The native host owns final confirmation. A preview consumes the current
  // sample and cannot contain a digest, clip or an operation identifier.
  const quality=(seq,state,extra={})=>send({type:'quality',seq,state,hint:'',pending:false,
    rev,version:0,generation:0,...extra})
  const preview=async(id,answers,motion=0)=>{
    const count=(await commands()).length
    await field('qualityPreview').focus()
    await press('Enter')
    await field('qualityPreview').evaluate(b=>b.click())
    const body=await request()
    const gen=Number(body.split(':')[4])
    assert.ok(Number.isSafeInteger(gen) && gen>0 && gen<=2147483647)
    assert.equal(body,['quality.preview',id,session,inspection,gen,answers,motion].join(':'))
    assert.deepEqual((await commands()).slice(count),[body])
    assert.ok(await visible('qualityProgress'))
    await state('closing')
    await clear()
    await dirty(true)
    return gen
  }
  await begin('preview')
  const filters=Buffer.from(labels.session).toString('base64')+'::'
  await field('findSession').fill(labels.session)
  await click('findVideos')
  await found(filters)
  await inspect()
  await video()
  assert.ok(await field('qualityPreview').isDisabled())
  await withdraw('court')
  assert.match(await result('court'),/撤回/)
  await undo('court')
  await dirty(false)
  await choose('court','good')
  await click('qualityConfirm')
  await choose('feet','adjust')
  assert.ok(await field('qualityPreview').isDisabled())
  await undo('feet')
  await withdraw('shake')
  await click('qualityConfirm')
  await readyToShake(false)
  const firstGen=await preview(1,'good,keep,keep,unknown')
  await sample('closed')
  await quality(2,'saved',{rev:rev+1,version:rev+1,generation:firstGen})
  assert.ok(await visible('qualityProgress'))
  await dirty(true)
  await press('Escape')
  await latest('quality.cancel:1')
  assert.equal(await request(),undefined)
  await quality(1,'cancelled')
  assert.ok(!await visible('qualityProgress') && await visible('sourceDialog'))
  assert.ok(await page.locator('#qualitySaved button').evaluate(b=>b===document.activeElement))
  await dirty(true)
  await video()
  await click('qualityRestore')
  assert.match(await result('shake'),/撤回/)
  assert.ok(await field('qualityPreview').isDisabled())
  await click('qualityConfirm')
  await watch()
  await choose('shake','adjust')
  await click('qualityConfirm')
  const currentGen=await preview(2,'good,keep,keep,adjust',1)
  assert.ok(currentGen>firstGen)
  await quality(1,'saved',{rev:rev+1,version:rev+1,generation:firstGen})
  await dirty(true)
  await sample('closed')
  ++rev
  await quality(2,'saved',{version:rev,generation:currentGen})
  await found(filters)
  await dirty(false)
  assert.ok(!await visible('sourceDialog'))
  assert.equal(await focus(),'qualityNotice')
  assert.equal(await field('findSession').inputValue(),labels.session)
  assert.match(await text('qualityNotice'),/已保存.*9/)
  assert.equal(await request(),undefined)
  pass('explicit-withdraw-undo-keep-cancel-recheck-motion-save-and-filters')

  await begin('late')
  await inspect()
  await video()
  await choose('feet','good')
  await click('qualityConfirm')
  await preview(1,'keep,good,keep,keep')
  await quality(1,'failed',{hint:'busy'})
  await latest('library.release:'+session)
  await sample('closed')
  await dirty(true)
  await video()
  await click('qualityRestore')
  await click('qualityConfirm')
  const changed=await preview(2,'keep,good,keep,keep')
  await sample('closed')
  await quality(2,'saved',{rev:rev+1,version:rev+1,generation:changed-1})
  await dirty(true)
  assert.doesNotMatch(await text('qualityNotice'),/已保存/)
  assert.ok(!await visible('qualityProgress'))
  pass('premature-result-releases-and-wrong-generation-retains-draft')

  await begin('pending')
  const pending=()=>quality(0,'pending',{pending:true})
  await pending()
  assert.ok(await visible('qualityLookup') && !await visible('qualityHint'))
  await inspect()
  await video()
  await choose('feet','good')
  await click('qualityConfirm')
  assert.ok(await field('qualityPreview').isDisabled())
  await leave()
  await click('qualityLookup')
  await latest('quality.lookup:1')
  const offer={type:'qualityReturn',seq:1,fingerprint:rows[0].fingerprint,
    clip:{stream,...full},choices:['unknown','keep','adjust','good']}
  await send({...offer,seq:2})
  await latest('quality.lookup:1')
  await send(offer)
  await latest('quality.conflict:1')
  assert.equal(await handoff(),undefined)
  await quality(1,'failed',{pending:true,hint:'conflict'})
  await dirty(true)
  assert.match(await text('qualityNotice'),/草稿/)
  await click('qualityLookup')
  await latest('quality.lookup:2')
  await send({...offer,seq:2,clip:{stream,...tail}})
  await latest('quality.conflict:2')
  await quality(2,'failed',{pending:true,hint:'invalid'})
  await click('qualityLookup')
  await latest('quality.lookup:3')
  const returned={...offer,seq:3,fingerprint:rows[2].fingerprint}
  await send(returned)
  await latest('quality.received:3')
  assert.equal(await handoff(),'3')
  const acknowledged=await commands()
  await send(returned)
  assert.deepEqual(await commands(),acknowledged)
  await quality(3,'returned')
  assert.equal(await handoff(),undefined)
  assert.match(await text('qualityHint'),/2/)
  assert.ok(!await visible('qualityLookup'))
  await inspect(2)
  await video()
  await click('qualityRestore')
  await readyToShake(false)
  assert.match(await result('court'),/撤回/)
  assert.match(await result('far'),/待确认/)
  assert.match(await text('qualityRestoreNote'),/稳定/)
  await click('qualityConfirm')
  assert.ok(await field('qualityPreview').isDisabled())
  await click('qualitySkipMotion')
  assert.ok(await field('qualityPreview').isEnabled())
  await leave()
  await inspect()
  await video()
  await click('qualityRestore')
  await values(['unknown','good','unknown','unknown'])
  await leave()
  await click('refresh')
  ++rev
  await snapshot()
  await pending()
  await click('qualityLookup')
  await latest('quality.lookup:4')
  await quality(4,'saved',{version:7})
  await dirty(true)
  assert.match(await text('qualityHint'),/2/)
  assert.match(await text('qualityNotice'),/已保存.*7/)
  assert.equal((await commands()).filter(c=>c.startsWith('quality.preview:')).length,0)
  pass('pending-lookup-conflict-observe-return-no-inherited-motion-no-replay')

  await begin('lost')
  await inspect()
  await video()
  await choose('far','good')
  await click('qualityConfirm')
  const originalGen=await preview(1,'keep,keep,good,keep')
  await sample('closed')
  await quality(1,'pending',{pending:true})
  await leave()
  await inspect()
  await video()
  await click('qualityRestore')
  await choose('far','adjust')
  await leave()
  await click('qualityLookup')
  await latest('quality.lookup:2')
  await quality(1,'saved',{generation:originalGen,rev:rev+1,version:rev+1})
  assert.ok(await visible('qualityProgress'))
  ++rev
  await quality(2,'saved',{pending:true,version:rev})
  await dirty(true)
  await found()
  assert.ok(await visible('qualityLookup'))
  await click('qualityLookup')
  await latest('quality.lookup:3')
  await quality(3,'saved',{version:rev})
  assert.ok(!await visible('qualityLookup'))
  await dirty(true)
  await inspect()
  await video()
  await click('qualityRestore')
  await values(['unknown','unknown','adjust','unknown'])
  pass('lost-receipt-lookup-advances-version-keeps-newer-same-clip-draft')

  await begin('readback',true)
  await pending()
  await click('qualityLookup')
  await latest('quality.lookup:1')
  await send(offer)
  await latest('quality.conflict:1')
  assert.equal(await handoff(),undefined)
  await dirty(false)
  await quality(1,'saved',{pending:true,version:6})
  assert.ok(await visible('qualityLookup'))
  await dirty(false)
  assert.match(await text('qualityNotice'),/未能核实/)
  await click('qualityLookup')
  await latest('quality.lookup:2')
  await quality(2,'saved',{version:6})
  assert.match(await text('qualityNotice'),/未能核实/)
  await click('qualityLookup')
  await latest('quality.lookup:3')
  await quality(3,'saved',{pending:true,version:6})
  assert.match(await text('qualityNotice'),/已保存.*6/)
  assert.ok(await visible('qualityLookup'))
  pass('reader-can-inspect-receipt-cannot-take-or-resolve')

  await begin('contradictions')
  await pending()
  await click('qualityLookup')
  await latest('quality.lookup:1')
  await quality(1,'failed',{hint:'stale',rev:rev+20,pending:true})
  assert.match(await text('qualityNotice'),/未能核实/)
  await click('qualityLookup')
  await latest('quality.lookup:2')
  await send({...offer,seq:2})
  await latest('quality.received:2')
  await quality(2,'saved',{version:6})
  assert.match(await text('qualityNotice'),/未能核实/)
  await dirty(true)
  await click('qualityLookup')
  await latest('quality.lookup:3')
  await quality(3,'saved',{version:6})
  assert.match(await text('qualityNotice'),/已保存.*6/)
  await dirty(true)
  await audit()
  pass('lookup-rejects-contradictions-and-cannot-advance-revision-on-failure')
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
      // Inject media events only for renderer state and protocol tests. No URL is fetched.
      window.players=[]
      let old
      const callbacks=new Map()
      const proto=HTMLVideoElement.prototype
      let id=0, shown=0
      Object.defineProperties(proto,{
        src:{set(value){this.setAttribute('data-synthetic-src',value);window.players.push(this)},
             get(){return this.getAttribute('data-synthetic-src')||''}},
        play:{value:async function(){this.playing=true;this.dispatchEvent(new Event('play'));this.dispatchEvent(new Event('playing'))}},
        pause:{value:function(){if(!this.paused){this.playing=false;this.dispatchEvent(new Event('pause'))}}},
        paused:{get(){return !this.playing}},
        currentTime:{set(n){this.time=n;this.pending=true;this.dispatchEvent(new Event('seeking'))},get(){return this.time||0}},
        videoWidth:{get(){return 960}},videoHeight:{get(){return 540}},readyState:{get(){return 4}},duration:{get(){return 10}},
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
        const v=window.players.at(-1)
        v.time=t
        const now=performance.now()
        const meta={mediaTime:t,presentationTime:now,presentedFrames:++shown}
        for(const cb of frame) cb(now,meta)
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

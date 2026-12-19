// TEST-112B. Two local HTML files, three freshly generated sources, no user data.
'use strict'
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const {pathToFileURL} = require('node:url')
const root = path.resolve(__dirname,'../..')
const hash = data => require('node:crypto').createHash('sha256').update(data).digest('hex')
const [version,folder] = process.argv.slice(2)
const base = 'd64d10ef7497'
const report = {task:'112B', synthetic:true, passed:false, phase:'verify', shots:{}, files:{},
  documents:0, downloads:0, opened:0, errors:[], checks:[], frames:[], videos:[], layouts:[], tabOrder:[]}
const clip = 'red-blue.mp4', portrait = 'green.webm'
const pins = {
  [clip]:'60e1b67cdc28944d3da26407f0698209d3c63dd2145ce29be5b18904c8f618d6',
  [portrait]:'1ec04b92c135a33408713aa03670285634e019640990eec4db0ecdd2d2a038d4',
  'audio.mp4':'998264181432f712f35fcdc8b0e1bab899bf30f161604d5b06f26efc418da8ce'
}
const files = {}
const sizes = [[1280,800],[1440,900],[830,760],[390,720],[320,480]]
const click = (p,s) => p.locator(s).click()
const fill = (p,s,v) => p.locator(s).fill(v)
const value = (p,s) => p.locator(s).inputValue()
const content = (p,s) => p.locator(s).textContent()
const visible = (p,s) => p.locator(s).isVisible()
const movie = (p,fn,arg) => p.locator('#film').evaluate(fn,arg)
const choice = name => '[data-choice="' + name + '"]'
const jump = '#row1 [data-type=seek]'
const file = (name,buffer,type='video/mp4') => ({name,buffer,mimeType:type})
let result, viewer, old, downloads

function dir(parent, name, create=false) {
  const d = path.join(parent,name)
  if (create) fs.mkdirSync(d)
  assert.ok(fs.lstatSync(d).isDirectory() && fs.realpathSync.native(d) === d)
  return d
}
function read(f) {
  const s = fs.lstatSync(f)
  assert.ok(s.isFile() && s.nlink === 1 && s.size <= 2**21 && fs.realpathSync.native(f) === f)
  return fs.readFileSync(f)
}
function local(name) {
  assert.match(name,/^[\w\u4e00-\u9fff.-]+(?:\/[\w\u4e00-\u9fff.-]+)*$/u)
  const fields = name.split('/')
  assert.ok(fields.every(f=>f !== '.' && f !== '..'))
  const leaf = fields.pop()
  return read(path.join(fields.reduce((d,part)=>dir(d,part),root),leaf))
}
function verify() {
  const folderFor = key => key === 'scorebook' ? base : version
  const inputs = {}
  for (const [key,html] of [['scorebook','羽迹-逐分本.html'],['playbook','羽迹-看球记分.html']]) {
    const d = 'out/'+key+'/'+folderFor(key)+'/'
    const raw = local(d+'manifest.json')
    const {build,...m} = JSON.parse(raw)
    assert.equal(build,folderFor(key))
    assert.equal(build,hash(JSON.stringify(m)).slice(0,12))
    assert.equal(m.html,html)
    assert.equal(m.sha256,hash(local(d+html)))
    if (key === 'scorebook')
      assert.equal(hash(raw),'a9501fb704c9f9bfb88c16763e9268797bbe1d46506080f248b6feab1c69c100')
    else {
      assert.equal(Object.keys(m.inputs).length,14)
      assert.equal(m.inputs['docs/08-评审记录/REVIEW-098-离线逐分本验收.md'],
        'ddc97e5e0012a0245e9c2ea22f3964b229178d4196bcd58bf23cef1c33cd617e')
    }
    for (const [name,pin] of Object.entries(m.inputs)) assert.equal(hash(local(name)),pin)
    inputs[key] = {build,sha256:m.sha256,manifest:hash(raw)}
    const url = pathToFileURL(path.join(root,d,html)).href
    if (key === 'playbook') viewer = url
    else old = url
  }
  const d = '.local/112b/'+folder+'/'
  const raw = local(d+'result.json')
  const source = JSON.parse(raw)
  assert.ok(source.passed === true && source.synthetic === true && source.task === '112B')
  assert.deepEqual(Object.keys(source.inputs).sort(),['out/app/3899847a1add/bundle.json','src/core/rl_files.py',
    'src/core/rl_media.py','src/core/rl_wire.py','tests/playbook/fixtures.py'])
  for (const [name,pin] of Object.entries(source.inputs)) assert.equal(hash(local(name)),pin)
  assert.deepEqual(Object.keys(source.files).sort(),Object.keys(pins).sort())
  for (const [name,pin] of Object.entries(pins)) {
    const bytes = local(d+name)
    assert.equal(bytes.length,source.files[name].bytes)
    assert.equal(hash(bytes),pin)
    assert.equal(source.files[name].sha256,pin)
    files[name] = file(name,bytes,name.endsWith('.mp4') ? 'video/mp4' : 'video/webm')
  }
  return {...inputs,folder,fixture:hash(raw),script:hash(read(__filename)),faults:hash(local('tests/playbook/faults.cjs'))}
}

function save(name,data,records=report.files) {
  fs.writeFileSync(path.join(result,name),data,{flag:'wx'})
  records[name] = {bytes:data.length,sha256:hash(data)}
}
async function shot(p,name,fullPage=true) {
  save(name+'.png',await p.screenshot({fullPage,animations:'disabled',caret:'hide'}),report.shots)
}
async function clean(p) {
  const state = await p.evaluate(async () => [navigator.onLine,localStorage.length,sessionStorage.length,
    (await indexedDB.databases()).length,'caches' in self ? (await caches.keys()).length : 0,window.name,
    ...performance.getEntriesByType('resource').filter(r=>!r.name.startsWith('blob:')).map(r=>r.initiatorType)])
  assert.deepEqual(state,[false,0,0,0,0,''])
  assert.deepEqual(await p.context().cookies(),[])
}
async function open(c,url=viewer) {
  const p = await c.newPage()
  report.opened++
  await p.goto(url)
  await p.locator('#jsWarning').waitFor({state:'hidden'})
  await clean(p)
  assert.equal(await value(p,'#title'),'')
  assert.equal(await p.locator('video').count(),0)
  return p
}
async function state(p,rev,score,ids) {
  const shown = await p.evaluate(()=>['revision','scoreA','scoreB'].map(id=>document.getElementById(id).textContent))
  assert.deepEqual(shown,['修订 '+rev+' / 1024',...score.map(String)])
  assert.deepEqual(await p.locator('#rows li').evaluateAll(rows=>rows.map(el=>el.id)),ids.map(i=>'row'+i))
}
async function start(p) {
  await fill(p,'#title','合成复盘')
  await p.locator('#number').selectOption('1')
  await p.locator('#mode').selectOption('singles')
  for (const [key,val] of [['rule','21'],['opening','zero']])
    await p.locator('input[name='+key+'][value="'+val+'"] + span').click({position:{x:8,y:10}})
  await click(p,'#start')
  await state(p,0,[0,0],[])
}
async function choose(p,source,selector='#pickVideo') {
  const [picker] = await Promise.all([p.waitForEvent('filechooser'),click(p,selector)])
  await picker.setFiles(source)
}
async function status(p,pattern) {
  await p.locator('#videoStatus').filter({hasText:pattern}).waitFor()
}
async function attach(p,name,as=files[name].name) {
  await choose(p,{...files[name],name:as})
  await p.locator('#useVideo').waitFor()
  const info = await movie(p,v=>[v.videoWidth,v.videoHeight,v.duration,v.paused,v.muted,v.controls,
    v.disableRemotePlayback,v.disablePictureInPicture,v.src.startsWith('blob:'),v.controlsList.contains('nodownload')])
  assert.deepEqual(info,[...(name === clip ? [320,180,4] : [180,320,2]),true,true,true,true,true,true,true])
  report.videos.push(info)
  assert.equal(await content(p,'#videoName'),as)
  assert.equal(await p.locator('#videoName *').count(),0)
  assert.ok(!await visible(p,'#videoTools'))
  await p.locator('#takeStart').evaluate(b=>b.click())
  assert.equal(await value(p,'#from'),'')
}
async function seek(p,t) {
  await movie(p,(v,t)=>{v.pause(); v.currentTime=t},t)
  await p.waitForFunction(t=>{
    const v=document.querySelector('#film')
    return !v.seeking && v.readyState>=2 && Math.abs(v.currentTime-t)<0.003
  },t)
}
async function pixel(p,channel) {
  await p.waitForFunction(channel=>{
    const v=document.querySelector('#film')
    const c=document.createElement('canvas')
    c.width=c.height=1
    const ctx=c.getContext('2d')
    ctx.drawImage(v,0,0,1,1)
    return ctx.getImageData(0,0,1,1).data[channel]>210
  },channel)
  const info=await movie(p,v=>{
    const c=document.createElement('canvas')
    c.width=c.height=1
    const ctx=c.getContext('2d')
    ctx.drawImage(v,0,0,1,1)
    return {time:v.currentTime,paused:v.paused,rgb:[...ctx.getImageData(0,0,1,1).data.slice(0,3)]}
  })
  assert.ok(info.paused && info.rgb.every((a,i)=>i===channel ? a>210 : a<35))
  report.frames.push(info)
}
async function checkLayouts(p,name) {
  for (const [width,height] of sizes) {
    await p.setViewportSize({width,height})
    await p.evaluate(()=>scrollTo(0,0))
    await shot(p,name+'-'+width)
    const layout=await p.evaluate(name=>{
      const problems=[]
      const targets=name==='dialog' ? '#confirm button,#question,#impactText,#scoreImpact' :
        'button,summary,video,#detail[open] :is(#from,#to,#note),#videoName,#position,#videoStatus:not(:empty)'
      const buttons=[...document.querySelectorAll(targets)]
        .filter(e=>e.getClientRects().length)
      if(name==='expanded' && !['from','to','note'].every(id=>buttons.some(e=>e.id===id))) problems.push(['missing','expanded'])
      if(name==='dialog' && !['yes','no','question','impactText','scoreImpact'].every(id=>buttons.some(e=>e.id===id))) problems.push(['missing','dialog'])
      for(const el of buttons) {
        const id=el.id || el.dataset.type || el.textContent
        el.scrollIntoView({block:'center',inline:'nearest'})
        const r=el.getBoundingClientRect()
        if (r.left<-.5 || r.right>innerWidth+.5 || el.scrollWidth>el.clientWidth+1) problems.push(['width',id])
        if (el.disabled) continue
        const center=document.elementFromPoint((r.left+r.right)/2,(r.top+r.bottom)/2)
        if(!el.contains(center))problems.push(['hit',id])
      }
      return {width:innerWidth,height:innerHeight,content:document.documentElement.scrollWidth,
        controls:buttons.length,problems}
    },name)
    report.layouts.push({name,...layout})
    assert.deepEqual(layout.problems,[])
    assert.ok(layout.controls>=(name==='dialog'?5:9) && layout.width>=layout.content)
  }
  await p.setViewportSize({width:1280,height:800})
}

async function confirm(p,accept=true) {
  await click(p,accept?'#yes':'#no')
  await p.waitForFunction(()=>!document.querySelector('#confirm').open && !document.querySelector('main').inert)
}
async function download(p,id,name) {
  const [d]=await Promise.all([p.waitForEvent('download'),click(p,id)])
  assert.equal(await d.failure(),null)
  const f=await d.path()
  assert.equal(path.dirname(f),downloads)
  const bytes=read(f)
  assert.doesNotMatch(bytes.toString(),/secret|red-blue|webm|mp4|blob:|file:/i)
  save(name,bytes)
  return bytes
}
const selectDraft = (p,b) => choose(p,file('game.json',b,'application/json'),'#open')
async function play(p) {
  await movie(p,v=>v.play())
  await p.waitForFunction(()=>document.querySelector('#film').currentTime>0.15)
}

async function exercise(c) {
  report.phase='v01'
  const p=await open(c)
  await start(p)
  assert.ok(!await visible(p,'#useVideo') && await visible(p,'#pickVideo'))
  await checkLayouts(p,'empty')
  await attach(p,clip,'secret-'+ '长'.repeat(40)+'-<b>xx</b>.mp4')
  await pixel(p,0)
  await p.locator('#useVideo').press('Enter')
  assert.ok(await visible(p,'#videoTools'))
  await click(p,'#takeEnd')
  await status(p,/结束应晚于开始/)
  assert.equal(await value(p,'#to'),'')
  report.checks.push('confirm-before-capture')
  report.phase='v02'
  await play(p)
  const live=await movie(p,v=>v.currentTime)
  assert.ok(live>0 && live<3.7)
  await movie(p,v=>v.pause())
  const paused=await movie(p,v=>v.currentTime)
  await p.waitForTimeout(100)
  assert.equal(await movie(p,v=>v.currentTime),paused)
  report.played=paused
  await seek(p,0.5008)
  await pixel(p,0)
  await p.locator('#takeStart').dblclick()
  assert.equal(await value(p,'#from'),'0:00:00.500')
  await seek(p,0.4)
  await click(p,'#takeEnd')
  await status(p,/结束应晚于开始/)
  assert.equal(await value(p,'#to'),'')
  await seek(p,2.7508)
  await pixel(p,2)
  await click(p,'#takeEnd')
  assert.equal(await value(p,'#to'),'0:00:02.750')
  await fill(p,'#note','手录 🏸')
  for (const id of ['#takeStart','#takeEnd']) {
    await play(p)
    await click(p,id)
    await status(p,/未改动原时间/)
    assert.equal(await movie(p,v=>v.paused),true)
  }
  assert.equal(await value(p,'#from'),'0:00:00.500')
  assert.equal(await value(p,'#to'),'0:00:02.750')
  await state(p,0,[0,0],[])
  await click(p,choice('A'))
  assert.doesNotMatch(await content(p,'#videoStatus'),/请先手动清空|未改动原时间/)
  for (const key of ['pending','let','training']) await click(p,choice(key))
  await state(p,4,[1,0],[1,2,3,4])
  assert.equal(await p.locator('[data-type=seek]').count(),1)
  await checkLayouts(p,'landscape')
  report.checks.push('live-progress','red-blue','time-floor','retained-capture','unscored')
  report.phase='v03'
  async function rewind() {
    await p.locator(jump).press('Enter')
    await status(p,/已暂停在回合 #1/)
    await pixel(p,0)
    assert.ok(Math.abs(await movie(p,v=>v.currentTime)-0.5)<0.002)
  }
  await rewind()
  await rewind()
  await state(p,4,[1,0],[1,2,3,4])
  await seek(p,2.8)
  await click(p,'#row1 [data-type=edit]')
  await click(p,'#takeStart')
  await status(p,/未改动原时间/)
  assert.equal(await value(p,'#note'),'手录 🏸')
  await play(p)
  await click(p,choice('B'))
  await p.locator('#confirm[open]').waitFor()
  assert.equal(await movie(p,v=>v.paused),true)
  await confirm(p)
  await state(p,5,[0,1],[1,2,3,4])
  await rewind()
  await click(p,'#undo')
  await confirm(p)
  await state(p,6,[1,0],[1,2,3,4])
  await click(p,'#redo')
  await confirm(p)
  await state(p,7,[0,1],[1,2,3,4])
  await rewind()
  report.checks.push('rewind-repeat','edit-undo-redo','modal-pause')
  report.phase='v04'
  await play(p)
  await click(p,'#configure')
  assert.equal(await movie(p,v=>v.paused),true)
  await click(p,'#cancelSettings')
  assert.equal(await movie(p,v=>v.paused),true)
  await click(p,'#detail summary')
  await fill(p,'#note','待填')
  await seek(p,0.875)
  await click(p,'#takeStart')
  await seek(p,1.875)
  await click(p,'#takeEnd')
  await click(p,choice('A'))
  assert.match(await content(p,'#feedback'),/重叠/)
  await state(p,7,[0,1],[1,2,3,4])
  await click(p,'#closeVideo')
  assert.equal(await p.locator('video').count(),0)
  await click(p,jump)
  await status(p,/先选择/)
  for (const [id,v] of [['#from','0:00:00.875'],['#to','0:00:01.875'],['#note','待填']])
    assert.equal(await value(p,id),v)
  await click(p,'#discard')
  await confirm(p)
  await attach(p,portrait)
  await click(p,jump)
  await status(p,/先选择/)
  await click(p,'#useVideo')
  await click(p,jump)
  await status(p,/超出当前片长/)
  await pixel(p,1)
  await checkLayouts(p,'portrait')
  await state(p,7,[0,1],[1,2,3,4])
  report.checks.push('settings-pause','overlap','draft-after-detach','shorter-portrait')
  report.phase='v06'
  const book=await download(p,'#download','draft.json')
  const txt=await download(p,'#export','scores.txt')
  const {book:body,sha256}=JSON.parse(book)
  assert.equal(hash(JSON.stringify(body)),sha256)
  assert.equal(body.ops.length,7)
  assert.deepEqual(body.ops[0].action,{type:'add',entry:{choice:'A',start:500,end:2750,note:'手录 🏸'}})
  assert.match(txt.toString(),/回合 #1　0:00:00\.500 – 0:00:02\.750　乙得分/)
  await clean(p)
  await p.close()
  const q=await open(c,old)
  await selectDraft(q,book)
  await confirm(q)
  await state(q,7,[0,1],[1,2,3,4])
  assert.deepEqual(await download(q,'#export','old-scores.txt'),txt)
  assert.deepEqual(await download(q,'#download','old-draft.json'),book)
  await click(q,choice('A'))
  const edited=await download(q,'#download','old-changed.json')
  await q.close()
  const r=await open(c)
  for(const damaged of [edited.subarray(0,-1),Buffer.from(edited.toString().replace('"schema":1','"schema":1,"schema":1')),
    Buffer.from(edited.toString().replace('2750','3250')),Buffer.from([255,255])]) {
    await selectDraft(r,damaged)
    await r.locator('#configError').filter({hasText:/无法打开/}).waitFor()
    assert.ok(!await visible(r,'#workspace'))
  }
  await selectDraft(r,edited)
  await confirm(r)
  await state(r,8,[1,1],[1,2,3,4,8])
  assert.equal(await r.locator('#film').count(),0)
  assert.deepEqual(await download(r,'#download','returned.json'),edited)
  await click(r,jump)
  await status(r,/先选择/)
  await attach(r,clip)
  await click(r,'#useVideo')
  await seek(r,3.25)
  await click(r,jump)
  await status(r,/已暂停在回合 #1/)
  await pixel(r,0)
  await clean(r)
  await r.close()
  report.checks.push('draft-both-ways','text-identity','reject-four','explicit-select-after-reopen')
}

async function edges(c) {
  report.phase='v04-boundaries'
  const p=await open(c)
  await fill(p,'#title','手动')
  await click(p,'#start')
  await attach(p,clip)
  await click(p,'#useVideo')
  await play(p)
  // Simulate the browser's background event separately from a real pause.
  await p.evaluate(()=>{
    Object.defineProperty(document,'hidden',{value:true,configurable:true})
    try { document.dispatchEvent(new Event('visibilitychange')) }
    finally { delete document.hidden }
  })
  assert.equal(await movie(p,v=>v.paused),true)
  await seek(p,1.5)
  await click(p,'#takeStart')
  await click(p,'#discard')
  await confirm(p)
  assert.equal(await value(p,'#from'),'')
  assert.doesNotMatch(await content(p,'#videoStatus'),/已填/)
  await click(p,'#takeStart')
  await click(p,choice('A'))
  assert.match(await content(p,'#feedback'),/同时填写/)
  assert.equal(await value(p,'#from'),'0:00:01.500')
  await seek(p,2.25)
  await click(p,'#takeEnd')
  await click(p,choice('A'))
  await state(p,1,[1,0],[1])
  assert.match(await content(p,'#scoreLabel'),/新增/)
  // The row can become obsolete while the seek is still waiting for its event.
  await p.evaluate(()=>{
    document.querySelector('#row1 [data-type=seek]').click()
    document.querySelector('[data-choice=B]').click()
  })
  await p.waitForFunction(()=>!document.querySelector('#film').seeking)
  await state(p,2,[1,1],[1,2])
  assert.doesNotMatch(await content(p,'#videoStatus'),/回合 #1/)
  await clean(p)
  await p.close()
  report.checks.push('simulated-hidden','discard-without-rows','partial-pair','unknown-start','obsolete-seek')

  const q=await open(c)
  const book={schema:1,id:'b'.repeat(32),base:{title:'上限',game:null,mode:'unknown',target:null,initial:null},
    ops:Array.from({length:256},(_,parent)=>({seq:parent+1,parent,action:{type:'add',entry:{
      choice:'pending',start:parent===0 ? 750 : null,end:parent===0 ? 1250 : null,note:''}}}))}
  const packed=Buffer.from(JSON.stringify({book,sha256:hash(JSON.stringify(book))}))
  await selectDraft(q,packed)
  await confirm(q)
  await attach(q,clip)
  await click(q,'#useVideo')
  await play(q)
  await click(q,'#takeStart')
  assert.equal(await movie(q,v=>v.paused),true)
  await status(q,/可编辑/)
  assert.equal(await value(q,'#from'),'')
  await click(q,jump)
  await status(q,/暂停在回合 #1/)
  assert.ok(Math.abs(await movie(q,v=>v.currentTime)-0.75)<0.002)
  await state(q,256,[0,0],Array.from({length:256},(_,i)=>i+1))
  await clean(q)
  await q.close()
  report.checks.push('at-capacity')
}

async function manualCorrections(c) {
  report.phase='v04-manual'
  const p=await open(c)
  await start(p)
  await attach(p,clip)
  await click(p,'#useVideo')
  await seek(p,0.625)
  await click(p,'#takeStart')
  await status(p,/已填开始.*625.*另一端/)
  await fill(p,'#note','保留本条')
  await click(p,'#takeStart')
  await status(p,/未改动原时间/)
  await fill(p,'#from','')
  const blank=async()=>assert.equal(await content(p,'#videoStatus'),'')
  await blank()
  await click(p,'#takeStart')
  await status(p,/已填开始.*625/)
  await fill(p,'#from','0:00.750')
  await blank()
  await fill(p,'#to','0:02.500')
  await blank()
  assert.equal(await value(p,'#note'),'保留本条')
  await checkLayouts(p,'expanded')
  await click(p,choice('A'))
  await state(p,1,[1,0],[1])
  await click(p,jump)
  await status(p,/暂停在回合 #1.*750/)
  await play(p)
  await blank()
  await click(p,jump)
  await status(p,/暂停在回合 #1.*750/)
  await seek(p,3.25)
  await blank()
  await state(p,1,[1,0],[1])
  report.checks.push('occupied-pause','manual-clear','manual-adjust','resume-after-jump','manual-seek-after-jump')
  await click(p,'#row1 [data-type=edit]')
  await fill(p,'#to','0:03.000')
  await click(p,choice('B'))
  await p.locator('#confirm[open]').waitFor()
  await checkLayouts(p,'dialog')
  await confirm(p,false)
  assert.equal(await value(p,'#to'),'0:03.000')
  await state(p,1,[1,0],[1])

  // Reach the time controls, expanded fields and the recorded row by real tab traversal.
  for(const [width,height] of [sizes[0],sizes.at(-1)]) {
    await p.setViewportSize({width,height})
    await p.locator('#closeVideo').focus()
    const targets=['takeStart','takeEnd','from','to','note','seek']
    const reached=[]
    for(let i=0;i<50 && targets.length;i++) {
      await p.keyboard.press('Tab')
      const key=await p.evaluate(()=>{
        const e=document.activeElement
        return e.id || e.dataset.type
      })
      if(key===targets[0]) reached.push(targets.shift())
    }
    assert.deepEqual(targets,[])
    await p.keyboard.press('Enter')
    await status(p,/暂停在回合 #1.*750/)
    assert.equal(await value(p,'#to'),'0:03.000')
    report.tabOrder.push({width,reached})
  }
  await clean(p)
  await p.close()
  report.checks.push('expanded-inputs','dialog-reachable','tab-through-player','edit-kept-on-jump')
}

async function revisionLimit(c) {
  report.phase='v04-limit'
  const p=await open(c)
  const book={schema:1,id:'c'.repeat(32),base:{title:'局末',game:1,mode:'singles',target:21,initial:[20,18]},
    ops:Array.from({length:1023},(_,parent)=>({seq:parent+1,parent,action:{
      ...(parent ? {type:'edit',id:1} : {type:'add'}),
      entry:{choice:'A',start:750,end:1250,note:String(parent)}}}))}
  const packed=Buffer.from(JSON.stringify({book,sha256:hash(JSON.stringify(book))}))
  await selectDraft(p,packed)
  await confirm(p)
  await state(p,1023,[21,18],[1])
  await attach(p,clip)
  await click(p,'#useVideo')
  await seek(p,2.125)
  await click(p,'#takeStart')
  await seek(p,3.125)
  await click(p,'#takeEnd')
  await state(p,1023,[21,18],[1])
  assert.match(await content(p,'#scoreNote'),/#1 达到预设局末/)
  await click(p,choice('B'))
  await state(p,1024,[21,19],[1,1024])
  assert.match(await content(p,'#scoreNote'),/局末后还有 1 条/)
  assert.match(await content(p,'#entryHint'),/已达 1024/)
  for(const selector of ['#from','#to','#note',choice('A'),'#undo','#configure'])
    assert.equal(await p.locator(selector).isDisabled(),true)
  await play(p)
  await click(p,'#takeEnd')
  assert.equal(await movie(p,v=>v.paused),true)
  await status(p,/上限/)
  assert.equal(await value(p,'#to'),'')
  await click(p,'#row1024 [data-type=seek]')
  await status(p,/暂停在回合 #1024/)
  assert.ok(Math.abs(await movie(p,v=>v.currentTime)-2.125)<0.002)
  await state(p,1024,[21,19],[1,1024])
  await clean(p)
  await p.close()
  report.checks.push('locked-pause','game-end','post-game','last-revision-rewind')
}

async function main() {
  assert.equal(process.argv.length,4)
  assert.match(version,/^[a-f0-9]{12}$/)
  assert.match(folder,/^tmp[a-z0-9_]{8}$/)
  report.inputs=verify()
  result=fs.mkdtempSync(path.join(dir(dir(root,'.local'),'112b'),'tmp'))
  console.log(path.basename(result))
  const temp=dir(result,'temp',true)
  for (const name of ['TEMP','TMP','TMPDIR']) process.env[name]=temp
  downloads=dir(result,'downloads',true)
  const runtime=path.join(require('node:os').homedir(),'.cache/codex-runtimes/codex-primary-runtime/dependencies/node')
  const meta=require.resolve('playwright/package.json',{paths:[root,runtime]})
  const {chromium}=require(path.dirname(meta))
  report.node=process.version
  report.playwright=require(meta).version
  const browser=await chromium.launch({channel:'chrome',headless:true,downloadsPath:downloads,
    args:['--disable-background-networking','--disable-sync','--disable-component-update','--disable-extensions']})
  try {
    report.chrome=browser.version()
    const c=await browser.newContext({offline:true,serviceWorkers:'block',acceptDownloads:true,
      viewport:{width:1280,height:800}})
    c.setDefaultTimeout(6000)
    const fail=kind=>report.errors.push({phase:report.phase,kind})
    const allowed=req=>(req.resourceType()==='document' && [old,viewer].includes(req.url())) ||
      (req.resourceType()==='media' && req.url().startsWith('blob:'))
    c.on('request',req=>{
      if(!allowed(req)) fail('unexpected '+req.resourceType())
      if (req.resourceType()==='document') report.documents++
    })
    await c.route('**/*',route=>{
      if(allowed(route.request())) return route.continue()
      fail('blocked resource')
      return route.abort()
    })
    c.on('page',p=>{
      for (const event of ['worker','crash','websocket','popup']) p.on(event,()=>fail(event))
      p.on('pageerror',e=>fail('script '+e.name))
      p.on('console',msg=>{ if(msg.type()==='error') fail('console') })
      p.on('download',()=>report.downloads++)
    })
    try {
      await exercise(c)
      report.phase='v05'
      const extra=await open(c)
      await start(extra)
      const failures=await require('./faults.cjs')(extra,files)
      assert.equal(new Set(failures).size,20)
      report.checks.push(...failures)
      await clean(extra)
      await extra.close()
      await edges(c)
      await manualCorrections(c)
      await revisionLimit(c)
      assert.equal(c.pages().length,0)
      assert.equal(report.documents,report.opened)
      assert.equal(report.downloads,6)
      assert.deepEqual(report.errors,[])
    } catch(error) {
      const page=c.pages().at(-1)
      if(page) await shot(page,'failure',false).catch(()=>{})
      throw error
    } finally {await c.close()}
  } finally {await browser.close()}
  assert.deepEqual(report.inputs,verify())
  for(const [k,v] of Object.entries({...report.shots,...report.files}))
    assert.equal(hash(read(path.join(result,k))),v.sha256)
  report.phase='complete'
  report.passed=true
}
main().catch(e=>{
  if (result) fs.writeFileSync(path.join(result,'failure.txt'),String(e.stack),{flag:'wx'})
  console.error(e.name,report.phase)
  process.exitCode=1
}).finally(()=>{
  if(!result)return
  const data=JSON.stringify(report,null,2)+'\n'
  fs.writeFileSync(path.join(result,'result.json'),data,{flag:'wx'})
  console.log(report.phase,hash(data))
})

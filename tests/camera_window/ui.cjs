'use strict'
// TEST-222. Exercise the actual renderer against an isolated, synthetic WebView bridge.
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const crypto = require('node:crypto')
const root = path.resolve(__dirname, '../..')
const runtime = path.join(require('node:os').homedir(), '.cache/codex-runtimes/codex-primary-runtime/dependencies/node')
const { chromium } = require(require.resolve('playwright', {paths:[root,runtime]}))
const origin = 'https://studio.invalid/'
const files = {'index.html':'text/html', 'app.js':'text/javascript', 'app.css':'text/css'}
const hash = bytes => crypto.createHash('sha256').update(bytes).digest('hex')
const report = {passed:false, synthetic:true, checks:[], errors:[], inputs:{}}
const pass = check => report.checks.push(check)
const dir = path.join(root,'.local','222-ui')
fs.mkdirSync(dir,{recursive:true})
assert.equal(fs.realpathSync.native(dir),dir)
const run = fs.mkdtempSync(path.join(dir,'run-'))
console.log(path.basename(run))
const write = (name,bytes) => fs.writeFileSync(path.join(run,name),bytes,{flag:'wx'})

const rev = 21, token = 'ab'.repeat(16)
const videos = ['reference','managed'].map((mode,n)=>({
  name:'同名长文件 & '+ 'X'.repeat(224)+'.mp4', mode, size:1092, fingerprint:String(n+1).repeat(64)
}))
const listed = videos.map(row=>({...row,labels:{session:'',opponent:'',goal:''},version:0,prior:null}))
const first = '-9007199254740997', end = '9223372036854775810'
const extent = (first,stop) => ({first,stop})
const whole = extent(first,null)
const risks = ['motion','fade','occlusion','lines','uncertain','uncertain'].map((reason,position)=>
  ({position,reason,span:extent('9','12')}))
const anchors = ['11','3','6','4','1'].map((pts,position)=>({position,pts}))
const counts = {scans:1,stable:0,risks:risks.length,opinions:1}
const events = [
  {revision:20,kind:'scan',level:'FINE',pending:true,counts},
  {revision:19,kind:'remove',survey:9},
  {revision:18,kind:'edit',level:'MANUAL',span:whole,cut:null,reason:'dismiss',undone:false},
  {revision:17,kind:'adjust',scan:4,index:1,span:null,undone:false},
  {revision:16,kind:'confirm',span:extent(first,'7')},
  {revision:15,kind:'undo',edit:14},
  {revision:14,kind:'edit',level:'MANUAL',span:whole,cut:'1',reason:'cut',undone:true},
  {revision:13,kind:'adjust',scan:4,index:0,span:extent('10','13'),undone:false},
  {revision:12,kind:'link',first,review:3,survey:null},
  {revision:10,kind:'link',first,review:3,survey:9},
  {revision:9,kind:'survey',span:whole,direction:'baseline-b',retained:false,anchors:anchors.length},
  {revision:8,kind:'adopt',scan:4},
  {revision:4,kind:'scan',level:'NORMAL',pending:false,counts}
]
const sections = [
  {start:0,stop:1,span:extent(first,'0'),ticks:'9007199254740997',blocked:['unscanned'],cuts:[]},
  {start:1,stop:2,span:extent('0','1'),ticks:'1',blocked:[],cuts:['cut','lines','motion']},
  {start:2,stop:20,span:extent('1',null),ticks:'9223372036854775809',
    blocked:['conflict','fade','lines','motion','occlusion','uncertain','unstable'],cuts:[]}
]
const summary = {head:20,frames:20,stream:2,rotation:90,first,end,numerator:3,denominator:10000,
  events:events.length,sections:sections.length,pending:1,links:2}
const collections = {events,sections,scans:[{position:0,span:whole}],stable:[],risks,anchors,
  opinions:[{position:0,span:whole,cut:'0',reason:'lines',level:'NORMAL'}]}

async function exercise(page) {
  const $ = s=>page.locator(s)
  const click = s=>$(s).click()
  const text = s=>$(s).innerText()
  const focused = item=>item.evaluate(el=>el===document.activeElement)
  const expect = async(...commands)=>assert.deepEqual(await page.evaluate(()=>window.sent.splice(0)),commands)
  const send = data=>page.evaluate(data=>chrome.webview.dispatchEvent(new MessageEvent('message',{data})),data)
  const dialog = $('#cameraDialog')
  const cards = $('.cameraButton')
  const rows = '#cameraRows'
  const body = $('#cameraDialog .panel-body')
  const status = ()=>text('#cameraStatus')
  let seq = 0
  async function start(readOnly) {
    seq = 0
    await page.goto(origin)
    await send({id:'a',ok:true,rev,result:{archive:'1'.repeat(32),recordings:2,readOnly}})
    await send({type:'privacy',enabled:true,generation:1,canRelax:!readOnly,pending:false,saved:true,notice:'ready'})
    await send({type:'library',rows:videos,offset:0,recordings:2,rev})
    await expect('archive.status','ui.ready')
    assert.equal(await cards.count(),2)
    assert.equal(await cards.first().innerText(),'机位历史')
  }
  async function bind(entries = listed, grant = token) {
    await expect('library.find:'+(++seq)+':0:::')
    if (grant) await send({type:'cameraGrant',seq,token:grant})
    await send({type:'catalog',seq,state:'found',rev,offset:0,recordings:2,matched:2,rows:entries})
  }
  async function open(index = 0) {
    await cards.nth(index).press('Enter')
    await bind()
    await expect('camera.open:'+(seq+1)+':'+token+':'+seq+':'+index)
    seq++
    assert.ok(await dialog.isVisible())
    assert.equal(await text('#cameraName'),videos[index].name)
    assert.ok((await text('#cameraDigest')).includes(videos[index].fingerprint.slice(-6)))
    assert.match(await status(),/正在读取机位历史/)
    assert.ok(await $('#refresh').isDisabled())
  }
  const result = (view='events',offset=0,event=null)=>({
    type:'camera',seq,state:'history',rev,token,view,event,offset,limit:4,availability:'available',summary,
    total:collections[view].length,rows:collections[view].slice(offset,offset+4)
  })
  async function act(selector,op,index) {
    await click(selector)
    await expect('camera.'+op+':'+(seq+1)+':'+token+':'+seq+(index===undefined?'':':'+index))
    seq++
    assert.equal(await $(rows+' li').count(),0)
  }
  const closing = ()=>'camera.close:'+seq+':'+token
  const esc = ()=>page.keyboard.press('Escape')
  async function layout(name,selector) {
    for (const [width,height] of [[1280,800],[740,480],[320,360]]) {
      await page.setViewportSize({width,height})
      write(name+'-'+width+'.png',await page.screenshot())
      const failures = await page.evaluate(selector=>{
        const problems=[]
        for (const el of document.querySelectorAll(selector)) {
          if (!el.getClientRects().length) continue
          el.scrollIntoView({block:'center',inline:'nearest'})
          const r=el.getBoundingClientRect()
          if (r.left < -1 || r.right > innerWidth+1 || el.scrollWidth > el.clientWidth+1)
            problems.push([el.id||el.tagName,'overflow',el.scrollWidth,el.clientWidth])
          if (el.matches('button:enabled,summary') &&
               !el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)))
            problems.push([el.id||el.tagName,'unreachable'])
        }
        return problems
      },selector)
      assert.deepEqual(failures,[],name+' '+width)
    }
    await page.setViewportSize({width:1280,height:800})
  }
  const elements = '#cameraDialog, #cameraDialog :is(.panel-body,button,li,p,summary,#cameraRange)'
  await start(true)
  await layout('cards','#recordings :is(.record-actions,button)')
  await cards.first().click()
  await bind([...listed].reverse())
  await expect()
  assert.ok(!await dialog.isVisible())
  for (const missing of [null,'Z'.repeat(32)]) {
    await start(false)
    await cards.first().click()
    await send({type:'cameraGrant',seq:2,token})
    await bind(listed,missing)
    await expect()
    assert.ok(!await dialog.isVisible())
  }
  pass('lazy-card-grant-swapped-name-missing-stale-and-malformed-grant')
  await start(true)
  await open()
  await page.clock.fastForward(17000)
  assert.match(await status(),/正在读取/)
  await send(result())
  assert.ok(await focused(body))
  assert.match(await text('#cameraSummary'),/档案版本 21.*本片最新修订 20/s)
  assert.match(await text(rows),/精扫.*待采用.*移除.*人工.*调界/s)
  assert.equal(await dialog.locator('input,video,form,a').count(),0)
  for (const key of ['Shift+Tab','Tab']) {
    await body.focus()
    for (let i=0;i<12;i++) {
      await page.keyboard.press(key)
      assert.ok(await dialog.evaluate(el=>el.contains(document.activeElement)))
    }
  }
  await layout('events',elements)
  await act('#cameraNext','next')
  await send(result('events',4))
  assert.match(await text(rows),/确认.*撤销.*14.*已撤销.*调界.*第 1.*10.*13/s)
  await act('#cameraNext','next')
  await send(result('events',8))
  const third = await text(rows)
  assert.match(third,/未关联标定/)
  assert.match(third,/机位修订 10 后补关联拍摄核对 3 与标定 9，原核对内容未改/)
  assert.match(third,/未保留/)
  const detail = (revision,view)=>'[data-revision="'+revision+'"] [data-detail="'+view+'"]'
  const anchorButton = detail(9,'anchors')
  await act(anchorButton,'anchors',2)
  await send(result('anchors',0,9))
  assert.match(await text(rows),/PTS 11.*PTS 3.*PTS 6.*PTS 4/s)
  await act('#cameraNext','next')
  await send(result('anchors',4,9))
  await act('#cameraReturn','back')
  await send(result('events',8))
  assert.ok(await focused($(anchorButton)))
  assert.equal(await text(rows),third)
  await act('#cameraNext','next')
  await send(result('events',12))
  for (const view of ['stable','scans','opinions','risks']) {
    const selector = detail(4,view)
    await act(selector,view,0)
    await send(result(view,0,4))
    if (view==='stable') assert.match(await status(),/无|空|0/)
    if (view==='opinions') assert.match(await text(rows),/场线.*PTS 0/s)
    if (view==='risks') {
      assert.match(await text(rows),/第 1.*PTS 9.*PTS 12/s)
      await act('#cameraNext','next')
      await send(result(view,4,4))
      assert.match(await text(rows),/第 5.*第 6/s)
      await layout('risks',elements)
      await act('#cameraPrev','prev')
      await send(result(view,0,4))
    }
    await act('#cameraReturn','back')
    await send(result('events',12))
    assert.ok(await focused($(selector)))
  }
  pass('reader-revisions-third-and-fourth-page-return-anchor-order-and-all-scan-collections')
  await act('#cameraSections','sections')
  await send(result('sections'))
  const parts = await dialog.innerText()
  for (const needle of [first,end,'3/10000','9223372036854775809','片尾','含起点','不含终点',
    '未扫','遮挡','场线','冲突','稳定','PTS 0','PTS 1','标定']) assert.ok(parts.includes(needle),needle)
  const millis = n=>{
    const ms=(BigInt(n)-BigInt(first))*3n/10n
    const pad=(value,size=2)=>String(value).padStart(size,'0')
    return [pad(ms/3600000n),pad(ms/60000n%60n),pad(ms/1000n%60n)].join(':')+'.'+pad(ms%1000n,3)
  }
  assert.equal(millis(0),millis(1))
  assert.ok(parts.split(millis(0)).length>=3)
  await layout('sections',elements)
  await act('#cameraEvents','events')
  await send(result())
  await esc()
  await expect(closing())
  assert.ok(await focused(cards.first()))
  pass('precise-large-signed-pts-relative-times-same-millisecond-and-tail')

  await start(false)
  for (const availability of ['empty','unsupported']) {
    await open(1)
    await send({...result(),availability,summary:null,rows:[],total:0})
    assert.match(await status(),availability==='empty'?/暂无|没有/:/不支持/)
    await click('#cameraClose')
    await expect(closing())
    assert.ok(await focused(cards.nth(1)))
  }
  await open()
  const late = result()
  await click('#cameraCancel')
  await expect(closing())
  assert.match(await status(),/正在取消/)
  await send(late)
  assert.match(await status(),/已取消/)
  assert.equal(await $(rows+' li').count(),0)
  await esc()
  await expect()
  await open(1)
  await send(late)
  assert.match(await status(),/正在读取/)
  await esc()
  await expect(closing())
  assert.ok(!await dialog.isVisible() && await cards.first().isDisabled())
  await send({type:'camera',seq,state:'cancelled'})
  assert.ok(await focused(cards.nth(1)))
  pass('both-storage-modes-empty-unsupported-cancel-late-and-close-while-reading')
  for (const hint of ['busy','timeout','stale','archive','space','denied','conflict','invalid','missing']) {
    await open()
    await send(result())
    await act('#cameraNext','next')
    await send({type:'camera',seq,state:'failed',hint})
    assert.match(await status(),/无法读取机位历史/)
    assert.equal(await $(rows+' li').count(),0)
    await esc()
    await expect()
  }
  pass('all-failure-hints-without-stale-data')
  for (const bad of [
    {rev:20},{token:'f'.repeat(32)},{offset:4},{event:4},{matrix:[]},
    {summary:{...summary, first:Number(first)}},{summary:{...summary, first:'-01'}},
    {rows:[...events.slice(0,3),{...events[3],index:-1}]}
  ]) {
    await start(true)
    await open()
    await send({...result(),...bad})
    assert.match(await status(),/无法读取机位历史/)
    assert.equal(await $(rows+' li').count(),0)
  }
  await start(true)
  await open()
  await send(result())
  await act(detail(20,'risks'),'risks',0)
  await send(result('risks',0,20))
  await act('#cameraReturn','back')
  const changed = structuredClone(result())
  changed.rows[0].counts.risks++
  await send(changed)
  assert.match(await status(),/无法读取机位历史/)
  await start(false)
  await open()
  await page.clock.fastForward(135001)
  assert.match(await status(),/超时|失联/)
  await send(result())
  assert.equal(await $(rows+' li').count(),0)
  pass('wrong-identity-malformed-page-parent-changed-and-watchdog')
  assert.equal(await page.evaluate(t=>document.documentElement.outerHTML.includes(t),token),false)
}

async function test() {
  for (const key of ['TMP','TEMP','TMPDIR']) process.env[key]=run
  const source = {}
  for (const name of Object.keys(files)) {
    source[name] = fs.readFileSync(path.join(root,'src/ui',name))
    report.inputs[name] = hash(source[name])
  }
  report.inputs.test = hash(fs.readFileSync(__filename))
  const browser = await chromium.launch({channel:'msedge',headless:true,args:[
    '--disable-background-networking','--disable-component-update','--disable-sync','--disable-extensions',
    '--mute-audio','--no-proxy-server','--host-resolver-rules=MAP * ~NOTFOUND']})
  try {
    report.browser = browser.version()
    const context = await browser.newContext({offline:true,serviceWorkers:'block',locale:'zh-CN',
      viewport:{width:1280,height:800},acceptDownloads:false})
    await context.route('**/*',route=>{
      const url = route.request().url()
      const name = url===origin ? 'index.html' : url.slice(origin.length)
      if (!url.startsWith(origin) || !Object.hasOwn(files,name)) {
        report.errors.push('unexpected request')
        return route.abort()
      }
      return route.fulfill({body:source[name],contentType:files[name]+'; charset=utf-8',
        headers:{'Content-Security-Policy':"default-src 'none'; style-src 'self'; script-src 'self'; media-src 'self'; base-uri 'none'; form-action 'none'"}})
    })
    await context.routeWebSocket('**/*',socket=>{ report.errors.push('websocket'); return socket.close() })
    const page = await context.newPage()
    await page.clock.install()
    page.on('pageerror',err=>report.errors.push(err.name))
    page.on('console',m=>{ if (m.type()==='error') report.errors.push('console') })
    page.setDefaultTimeout(4000)
    await page.addInitScript(()=>{
      const bridge = new EventTarget()
      window.sent=[]
      bridge.postMessage = command=>window.sent.push(command)
      Object.defineProperty(window.chrome,'webview',{value:bridge})
    })
    try {
      await exercise(page)
      assert.deepEqual(report.errors,[])
      for (const name of Object.keys(files)) assert.equal(hash(fs.readFileSync(path.join(root,'src/ui',name))),report.inputs[name])
    } catch (error) {
      write('failure.png',await page.screenshot())
      throw error
    } finally { await context.close() }
  } finally { await browser.close() }
  report.passed=true
}

test().catch(error=>{
  write('failure.txt',String(error.stack))
  console.error(error.name)
  process.exitCode=1
}).finally(()=>{
  const result=JSON.stringify(report,null,2)+'\n'
  write('result.json',result)
  console.log('passed',report.passed,'checks',report.checks.length,hash(result))
})

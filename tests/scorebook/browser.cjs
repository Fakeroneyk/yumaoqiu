// TEST-112A s01–07. Desktop Chrome, one immutable build and a new offline profile.
'use strict'
const assert = require('node:assert/strict')
const {createHash} = require('node:crypto')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const {pathToFileURL} = require('node:url')

const root = path.resolve(__dirname, '../..')
const html = '羽迹-逐分本.html'
const sha = raw => createHash('sha256').update(raw).digest('hex')
const json = object => Buffer.from(JSON.stringify(object))
const canonical = object => JSON.stringify(object, (_, value) =>
  value && typeof value === 'object' && !Array.isArray(value)
    ? Object.fromEntries(Object.keys(value).sort().map(key => [key, value[key]])) : value)
const report = {task:'112A', synthetic:true, passed:false, phase:'inputs', cases:[], files:{},
  layouts:[], exports:[], checks:[], errors:[], downloads:0, documents:0, opened:0}
const title = '周三双打 <甲&乙> 🏸'
const note = '看回放 <b>net</b> & 网前 🏸'
const labels = {A:'甲得分', B:'乙得分', pending:'待核', let:'重发', replay:'跳过重播', training:'训练'}
const base = {title, game:2, mode:'doubles', target:21, initial:[13,11]}
const sizes = [[1280,800],[1440,900],[830,760],[390,720],[320,480]]
let folder, url

function directory(parent, name, create = false) {
  const dir = path.join(parent, name)
  if (create && !fs.existsSync(dir)) fs.mkdirSync(dir)
  assert.ok(fs.lstatSync(dir).isDirectory() && fs.realpathSync.native(dir) === dir, name)
  return dir
}

function readFile(file) {
  const stat = fs.lstatSync(file)
  assert.ok(stat.isFile() && stat.nlink === 1 && fs.realpathSync.native(file) === file)
  return fs.readFileSync(file)
}

function read(name) {
  const parts = name.split('/')
  const file = parts.pop()
  const parent = parts.reduce((dir, part) => directory(dir, part), root)
  return readFile(path.join(parent, file))
}

function save(name, bytes) {
  fs.writeFileSync(path.join(folder, name), bytes, {flag:'wx'})
  report.files[name] = {bytes:bytes.length, sha256:sha(bytes)}
}

function checkBuild(version) {
  const d3 = 'docs/06-测试与验收/D3-冻结清单.json'
  const product = '羽迹-v1.1-产品设计.html'
  const tech = '羽迹-v1.1-技术设计.html'
  const dir = 'out/scorebook/' + version + '/'
  const raw = read(dir + 'manifest.json')
  const manifest = JSON.parse(raw)
  assert.equal(raw.toString(), canonical(manifest) + '\n')
  const {build, ...body} = manifest
  assert.equal(build, version)
  assert.equal(sha(canonical(body)).slice(0,12), version)
  const sources = [d3, product, tech, 'tools/build_scorebook.py', 'src/core/rl_files.py',
    ...['index.html','book.css','ledger.js','page.js'].map(name => 'components/rl_scorebook/' + name)]
  const inputs = Object.fromEntries(sources.map(name => [name, sha(read(name))]))
  assert.deepEqual(body, {html, sha256:sha(read(dir + html)), inputs})
  assert.equal(inputs[d3], '25a3051ca0f27eed734686b2dd6df531d057b4323aa6e57dfb3b6e1bc2b65f16')
  const {frozen} = JSON.parse(read(d3))
  for (const name of [product, tech]) assert.equal(inputs[name], frozen[name])
  return {...manifest, manifest:sha(raw), script:sha(read('tests/scorebook/browser.cjs'))}
}

function phase(name) { report.phase = name }
function done(name) {
  assert.deepEqual(report.errors, [])
  report.cases.push(name)
}
async function shot(p, name, fullPage = true) {
  save(name + '.png', await p.screenshot({fullPage, animations:'disabled', caret:'hide'}))
}
async function storage(p, label) {
  assert.equal(p.url(), url)
  const counts = await p.evaluate(async () => [navigator.onLine, localStorage.length, sessionStorage.length,
    (await indexedDB.databases()).length, 'caches' in self ? (await caches.keys()).length : 0,
    window.name.length, performance.getEntriesByType('resource').filter(r => !r.name.startsWith('blob:')).length])
  assert.deepEqual(counts, [false,0,0,0,0,0,0], label)
  assert.deepEqual(await p.context().cookies(), [])
  report.checks.push(label)
}

async function fresh(context) {
  const p = await context.newPage()
  report.opened++
  await p.goto(url)
  await p.locator('#jsWarning').waitFor({state:'hidden'})
  assert.equal(await p.locator('#setup').isVisible(), true)
  assert.equal(await p.locator('#title').inputValue(), '')
  assert.equal(await p.locator('#number').inputValue(), '')
  assert.equal(await p.locator('#mode').inputValue(), 'unknown')
  assert.equal(await p.locator('[name=rule]:checked').inputValue(), '')
  assert.equal(await p.locator('[name=opening]:checked').inputValue(), 'unknown')
  assert.equal(await p.locator('#workspace').isVisible(), false)
  assert.equal(await p.locator('#rows li').count(), 0)
  await storage(p, 'open-' + report.opened)
  return p
}

async function focused(p, selector) {
  // Wait for native focus and scrolling, not a scripted .focus() on the expected control.
  await p.waitForFunction(s => {
    const el = document.activeElement
    if (!el.matches(s)) return false
    const r = el.getBoundingClientRect()
    return el.contains(document.elementFromPoint(r.left + r.width/2, r.top + r.height/2))
  }, selector, {timeout:2500})
}

async function layout(p, name) {
  const metrics = await p.evaluate(() => {
    const active = document.querySelector('dialog[open]') || document.body
    const problems = []
    const text = 'h1,h2,h3,li,p,small,legend,.segments span,.score strong'
    const buttons = 'button,summary,select,.segments label,input:not([type=radio],[type=file])'
    const shown = el => el.getClientRects().length &&
      (!el.closest('details:not([open])') || el.closest('summary'))
    const controls = [...active.querySelectorAll(buttons)].filter(shown)
    const label = el => el.id || el.tagName + '-' + (el.dataset.type || el.dataset.choice || '')
    for (const el of [...controls,...active.querySelectorAll(text)]) {
      if (!shown(el)) continue
      const r = el.getBoundingClientRect()
      if (r.left < -0.5 || r.right > innerWidth + 0.5) problems.push(['outside', label(el)])
      if (!el.matches('input,select') && el.clientWidth && el.scrollWidth > el.clientWidth + 1)
        problems.push(['cropped', label(el)])
    }
    // Bring even offscreen controls into the nearest scroll container. Chrome
    // should hit the intended element, including nested button text and icons.
    for (const el of controls) {
      if (el.disabled) continue
      el.scrollIntoView({block:'center', inline:'nearest', behavior:'instant'})
      const r = el.getBoundingClientRect()
      const hit = document.elementFromPoint(r.left + r.width/2, r.top + r.height/2)
      if (!el.contains(hit)) problems.push(['covered', label(el), hit && label(hit)])
    }
    return {width:innerWidth, height:innerHeight, documentWidth:document.documentElement.scrollWidth,
      controls:controls.length, problems}
  })
  report.layouts.push({name, ...metrics})
  assert.ok(metrics.controls && metrics.documentWidth <= metrics.width, name)
  assert.deepEqual(metrics.problems, [], name)
}

async function widths(p, name) {
  for (const [width,height] of sizes) {
    await p.setViewportSize({width,height})
    await p.evaluate(() => window.scrollTo(0,0))
    const id = name + '-' + width
    await shot(p, id)
    await layout(p, id)
  }
  await p.setViewportSize({width:1280,height:800})
  await p.evaluate(() => window.scrollTo(0,0))
}

const choice = key => '#quick button[data-choice="' + key + '"]'
const rowControl = (id, type) => '#row' + id + ' button[data-type="' + type + '"]'
const click = (p, selector) => p.locator(selector).click()
const fill = (p, selector, text) => p.locator(selector).fill(text)
const text = (p, selector) => p.locator(selector).textContent()
const contains = async (p, selector, pattern) => assert.match(await text(p, selector), pattern, selector)
const radio = (p, name, value) =>
  p.locator('input[name="' + name + '"][value="' + value + '"] + span').click({position:{x:8,y:10}})
const waitIdle = p => p.waitForFunction(() => !document.querySelector('main').inert &&
  !document.querySelector('#confirm').open)

async function settings(p, c) {
  await fill(p, '#title', c.title)
  await p.locator('#number').selectOption(String(c.game ?? ''))
  await p.locator('#mode').selectOption(c.mode)
  await radio(p, 'rule', c.target ?? '')
  if (c.initial?.some(Boolean)) {
    await radio(p, 'opening', 'known')
    await fill(p, '#a', String(c.initial[0]))
    await fill(p, '#b', String(c.initial[1]))
  } else await radio(p, 'opening', c.initial ? 'zero' : 'unknown')
}

async function start(p, c) {
  await settings(p, c)
  await click(p, '#start')
  await p.locator('#workspace').waitFor()
  assert.equal(await text(p, '#heading'), c.title)
  assert.equal(await p.locator('#heading > *').count(), 0)
  await state(p, 0, c.initial || [0,0], [])
  assert.equal(await p.locator('#undo').isDisabled(), true)
  assert.equal(await p.locator('#redo').isDisabled(), true)
}

async function state(p, rev, score, ids) {
  await waitIdle(p)
  assert.equal(await text(p, '#revision'), '修订 ' + rev + ' / 1024')
  assert.deepEqual([Number(await text(p, '#scoreA')), Number(await text(p, '#scoreB'))], score)
  if (ids) assert.deepEqual(await p.locator('#rows li').evaluateAll(rows => rows.map(el => el.id)),
    ids.map(id => 'row' + id))
}

async function confirm(p, expected, accepted = true) {
  await p.locator('#confirm[open]').waitFor()
  for (const pattern of [].concat(expected)) await contains(p, '#impact', pattern)
  assert.equal(await p.locator('main').evaluate(el => el.inert), true)
  await click(p, accepted ? '#yes' : '#no')
  await waitIdle(p)
}

async function details(p, from, to, memo) {
  if (!await p.locator('#detail').evaluate(el => el.open)) await click(p, '#detail summary')
  await fill(p, '#from', from)
  await fill(p, '#to', to)
  await fill(p, '#note', memo)
}

async function oversized(context) {
  phase('s01-s04-overflow')
  const failed = []
  report.inputs = []
  for (const [id, value, reason] of [
    ['a','100',/整数/], ['b','200',/整数/], ['title','名'.repeat(49),/48/],
    ['from','99:59:59.9989',/分:秒/], ['to','99:59:59.9999',/分:秒/],
    ['note','尾'.repeat(121),/120/]
  ]) {
    const p = await fresh(context)
    const config = ['a','b','title'].includes(id)
    if (config) await settings(p,base)
    else {
      await start(p,base)
      await details(p,'99:59:59.998','99:59:59.999','')
    }
    const field = p.locator('#'+id)
    await field.click()
    await p.keyboard.press('Control+a')
    await p.keyboard.insertText(value)
    const inserted = await field.inputValue()
    await click(p,config ? '#start' : choice('A'))
    await waitIdle(p)
    const message = await text(p, config ? '#configError' : '#feedback')
    const retained = await field.inputValue() === value
    const accepted = config ? await p.locator('#workspace').isVisible() : !!await p.locator('#rows li').count()
    report.inputs.push({id, value, inserted, retained, accepted, message})
    if (inserted !== value || accepted || !retained || !reason.test(message)) failed.push(id)
    await p.close()
  }
  assert.deepEqual(failed, [])
}

async function multiline(context) {
  phase('s01-s04-multiline')
  const p = await fresh(context)
  await settings(p,base)
  for (const id of ['a','b','title','from','to','note']) {
    if (id === 'from') {
      await start(p,base)
      await details(p,'0:01','0:02','原备注')
    }
    const field = p.locator('#'+id)
    const original = await field.inputValue()
    for (const type of ['paste','drop']) {
      const stopped = await field.evaluate((input, type) => {
        const transfer = new DataTransfer()
        transfer.setData('text/plain','1\r\n2')
        const props = {cancelable:true, bubbles:true, clipboardData:transfer, dataTransfer:transfer}
        const event = type === 'paste' ? new ClipboardEvent(type,props) : new DragEvent(type,props)
        return !input.dispatchEvent(event)
      },type)
      assert.equal(stopped,true)
      assert.equal(await field.inputValue(),original)
      await contains(p,['a','b','title'].includes(id) ? '#configError' : '#feedback',/单行/)
    }
  }
  await state(p,0,[13,11],[])
  await p.close()
}

async function rules(context) {
  phase('s01')
  const p = await fresh(context)
  await widths(p, 'setup')
  await settings(p, {...base, initial:[21,0]})
  await click(p, '#start')
  await contains(p, '#configError', /已达到局末/)
  for (const invalid of ['-1', '00', '31']) {
    await fill(p, '#a', invalid)
    await click(p, '#start')
    await contains(p, '#configError', /整数/)
    assert.ok(await p.locator('#setup').isVisible())
  }
  await start(p, {...base, target:null, initial:null, mode:'unknown', game:null})
  await click(p, choice('A'))
  await state(p, 1, [1,0], [1])
  await contains(p, '#scoreLabel', /本稿新增得分/)
  await contains(p, '#scoreNote', /无法判断局末/)
  await click(p, '#configure')
  await settings(p, {...base, target:null, initial:[29,11]})
  await click(p, '#start')
  await confirm(p, /暂记 30∶11/)
  await state(p, 2, [30,11], [1])
  await contains(p, '#scoreNote', /无法判断局末/)
  await p.close()

  phase('s02')
  for (const [target, cap, side] of [[21,30,11],[15,21,8]]) {
    const tie = target - 1
    const c = {...base, mode:'singles', target}
    const q = await fresh(context)
    await start(q, {...c, initial:[tie,tie]})
    await q.locator(choice('A')).dblclick()
    await state(q, 1, [target,tie], [1])
    await contains(q, '#scoreNote', /尚未达到/)
    await click(q, choice('A'))
    await state(q, 2, [target+1,tie], [1,2])
    await contains(q, '#scoreNote', /#2 达到预设局末/)
    for (const key of ['pending','let','replay','training','B']) await click(q, choice(key))
    await state(q, 7, [target+1,target], [1,2,3,4,5,6,7])
    await contains(q, '#scoreNote', /1 条待核未计分.*#2 达到预设局末.*还有 2 条得分或重发/)
    await q.close()
    const r = await fresh(context)
    await start(r, {...c, initial:[cap-1,cap-1]})
    await click(r, choice('B'))
    await state(r, 1, [cap-1,cap], [1])
    await contains(r, '#scoreNote', /#1 达到预设局末/)
    await r.close()
    const s = await fresh(context)
    await start(s, {...c, game:3, initial:[side-1,side-1]})
    for (const key of ['A','B','B']) await click(s, choice(key))
    await state(s, 3, [side,side+1], [1,2,3])
    await contains(s, '#scoreNote', /#1 后换边，甲乙不变/)
    assert.equal((await text(s,'#scoreNote')).split('换边').length, 2)
    await s.close()
  }
  done('s02')
}

const entry = (choice, start=null, end=null, note='') => ({choice,start,end,note})
const operations = actions => actions.map((action,parent) => ({seq:parent+1,parent,action}))
const envelope = book => json({book,sha256:sha(json(book))})
const first = entry('A',1,2,note)
const second = entry('B',2,3)
const rows = [first,second,...['let','training','pending','replay','A','A'].map(key => entry(key))]
const ids = [1,2,3,4,5,6,7,8]
const moved = [1,2,3,4,5,6,8,7]
const actions = [...rows.map(entry => ({type:'add',entry})),
  {type:'move',id:8,delta:-1},
  {type:'edit',id:1,entry:{...first,choice:'B'}},
  {type:'edit',id:2,entry:{...second,choice:'training'}},
  {type:'undo'}, {type:'redo'}, {type:'config',config:{...base,initial:[13,12]}}, {type:'undo'}]

async function record(p) {
  phase('s01-late-start')
  await start(p, base)
  await contains(p, '#origin', /起分 13∶11/)
  await contains(p, '#gameInfo', /双打/)
  await contains(p, '#scoreNote', /局中起记/)
  done('s01')

  phase('s04')
  for (const [from,to] of [['0:01',''],['','0:02'],['0:02','0:01'],['1:61','2:00'],
    ['-1:00','2:00'],['1:00.0000','2:00'],['99:59:59.99','100:00:00']]) {
    await details(p,from,to,note)
    await click(p,choice('A'))
    await focused(p,'#feedback')
    await contains(p,'#feedback',/时刻|分:秒/)
    await state(p,0,[13,11],[])
    for (const [id,value] of [['from',from],['to',to],['note',note]])
      assert.equal(await p.locator('#'+id).inputValue(),value)
  }
  await details(p,'0:00.001','0:00.002',note)
  await click(p,choice('A'))
  assert.equal(await text(p,'#row1 .memo'),note)
  assert.equal(await p.locator('#row1 .memo *').count(),0)
  await details(p,'0:00.001','0:00.004','')
  await click(p,choice('B'))
  await contains(p,'#feedback',/重叠/)
  await state(p,1,[14,11],[1])
  await details(p,'0:00.002','0:00.003','')
  await click(p,choice('B'))
  await click(p,rowControl(1,'down'))
  await contains(p,'#feedback',/重叠/)
  await state(p,2,[14,12],[1,2])
  for (const row of rows.slice(2)) await click(p,choice(row.choice))
  await state(p,8,[16,12],ids)
  await contains(p,'#counts',/8 个回合.*1 条待核.*6 条缺时刻/)
  assert.equal(await p.locator('#detail').evaluate(el => el.open),false)
  await widths(p,'scores')
  await click(p,'#detail summary')
  assert.equal(await p.locator('#detail').evaluate(el => el.open),true)
  for (const id of ['from','to','note']) assert.ok(await p.locator('#'+id).isVisible())
  await widths(p,'expanded')
  assert.ok(await p.locator(rowControl(1,'up')).isDisabled())
  assert.ok(await p.locator(rowControl(8,'down')).isDisabled())
  await details(p,'99:59:59.998','99:59:59.999',note)
  for (const control of ['#configure','#download','#export','#undo',rowControl(2,'edit'),rowControl(8,'up')]) {
    await click(p,control)
    await contains(p,'#feedback',/请先/)
    await focused(p,'#feedback')
    assert.equal(await p.locator('#note').inputValue(),note)
    await state(p,8,[16,12],ids)
  }
  await click(p,'#discard')
  await confirm(p,/原样保留/,false)
  assert.equal(await p.locator('#to').inputValue(),'99:59:59.999')
  await click(p,'#discard')
  await confirm(p,/原样保留/)
  assert.equal(await p.locator('#note').inputValue(),'')
  assert.equal(report.downloads,0)
  done('s04')

  phase('s03')
  for (const accept of [false,true]) {
    await click(p,rowControl(8,'up'))
    await confirm(p,[/第 7 条.*#7.*#8/s,/暂记 16∶12 → 暂记 16∶12/],accept)
    await state(p,accept ? 9 : 8,[16,12],accept ? moved : ids)
  }
  await click(p,rowControl(1,'edit'))
  await click(p,choice('A'))
  await contains(p,'#feedback',/没有变化/)
  await click(p,'#cancelEdit')
  await confirm(p,/原样保留/,false)
  await click(p,choice('B'))
  await confirm(p,[/#1 甲得分.*#1 乙得分/s,/暂记 16∶12 → 暂记 15∶13/],false)
  await state(p,9,[16,12],moved)
  assert.equal(await p.locator('#note').inputValue(),note)
  await click(p,choice('B'))
  await confirm(p,/第 1 条起重新核算/)
  await state(p,10,[15,13],moved)
  await click(p,rowControl(2,'edit'))
  await click(p,choice('training'))
  await confirm(p,[/#2 乙得分.*#2 训练/s,/暂记 15∶12/])
  await state(p,11,[15,12],moved)
  await click(p,'#undo')
  await confirm(p,/暂记 15∶13/)
  await state(p,12,[15,13],moved)
  await click(p,'#redo')
  await confirm(p,/暂记 15∶12/)
  await state(p,13,[15,12],moved)
  await click(p,'#configure')
  await fill(p,'#b','12')
  await click(p,'#start')
  await confirm(p,/起分13∶11.*起分13∶12/s)
  await state(p,14,[15,13],moved)
  await click(p,'#undo')
  await confirm(p,/暂记 15∶12/)
  await state(p,15,[15,12],moved)
  assert.equal(await p.locator('#redo').isEnabled(),true)
}

async function download(p, edit, rev, name, trigger) {
  const selector = edit ? '#download' : '#export'
  const total = report.downloads
  const [d] = await Promise.all([p.waitForEvent('download'), trigger ? trigger() : click(p,selector)])
  const prefix = (edit ? '羽迹-逐分工作稿' : '羽迹-逐分表') + '-r' + rev + '-'
  const ext = edit ? '.json' : '.txt'
  const file = d.suggestedFilename()
  assert.match(file, new RegExp('^' + prefix + '[a-f0-9]{8}\\' + ext + '$'))
  assert.equal(await d.failure(),null)
  const location = await d.path()
  assert.equal(path.dirname(location),directory(folder,'downloads'))
  const bytes = readFile(location)
  save(name + ext,bytes)
  await waitIdle(p)
  await contains(p,'#status',/^已请求下载/)
  assert.doesNotMatch(await text(p,'#status'),/已保存|保存成功/)
  assert.equal(report.downloads,total+1)
  assert.ok(!report.exports.includes(file))
  report.exports.push(file)
  return bytes
}

function checkText(bytes,id) {
  const lines = [
    '羽迹 · 单局逐分表（手录）','场次简称　' + title,'工作稿　' + id + '　修订 15',
    '局次　第 2 局　双打','预设　21 分制，30 封顶',
    '甲∶乙　起分 13∶11　本稿新增 2∶1　暂记比分 15∶12','共 8 回合　待核 1 条　缺手录时刻 6 条',
    '从局中起记，起分之前的回合未录入。','按已记得分尚未达到预设局末。','仍有待核回合，暂未计分。',
    '重发由原发球员重发。重播和训练不计分。','手录时刻仅供查找，未核验录像或整场成绩。',''
  ]
  const keys = ['B','training','let','training','pending','replay','A','A']
  for (const [i,key] of keys.entries()) {
    const time = ['0:00:00.001 – 0:00:00.002','0:00:00.002 – 0:00:00.003'][i] || '时刻未记'
    const score = i < 6 ? '13∶12' : i === 6 ? '14∶12' : '15∶12'
    lines.push('第 ' + (i+1) + ' 条　回合 #' + moved[i] + '　' + time + '　' +
      labels[key] + '　甲∶乙 ' + score + (i ? '' : '　备注 ' + note))
  }
  assert.deepEqual(bytes,Buffer.from('\ufeff' + lines.join('\r\n') + '\r\n'))
}

const fileInput = buffer => ({name:'test.json',mimeType:'application/json',buffer})
async function choose(p,bytes) {
  const [picker] = await Promise.all([p.waitForEvent('filechooser'),click(p,'#open')])
  await picker.setFiles(fileInput(bytes))
}

async function rejectBad(p,bytes,book) {
  const invalid = {
    truncated:bytes.subarray(0,-3), encoding:Buffer.from([0xff,0xfe]),
    bom:Buffer.concat([Buffer.from('\ufeff'),bytes]), oversized:Buffer.alloc(2097153,32),
    digest:json({book,sha256:'0'.repeat(64)}),
    duplicate:Buffer.from(bytes.toString().replace('"schema":1','"schema":1,"schema":1'))
  }
  for (const [key,alter] of Object.entries({
    stale:b=>b.ops[5].parent=1, undo:b=>b.ops[0].action={type:'undo'},
    missing:b=>delete b.base.title, extra:b=>b.ops[1].action.extra=true,
    mode:b=>b.base.mode='other', overlong:b=>b.base.title='A'.repeat(49),
    type:b=>b.ops[0].action.entry.start='1', unknown:b=>b.ops[8].action.type='forget',
    overlap:b=>b.ops[1].action.entry.start=1, branch:b=>b.ops[13].action.config.initial=[21,5]
  })) {
    const copy = structuredClone(book)
    alter(copy)
    invalid[key] = envelope(copy)
  }
  for (const [name,data] of Object.entries(invalid)) {
    phase('s05-reject-' + name)
    await fill(p,'#title',name)
    await choose(p,data)
    await p.locator('#configError').waitFor()
    await waitIdle(p)
    await contains(p,'#configError',/无法打开/)
    assert.equal(await p.locator('#file').inputValue(),'')
    assert.equal(await p.locator('#title').inputValue(),name)
    assert.ok(await p.locator('#workspace').isHidden())
    report.checks.push('rejected-' + name)
  }
}

async function roundTrip(context,p) {
  phase('s05-download')
  const bytes = await download(p,true,15,'history')
  const {book} = JSON.parse(bytes)
  assert.match(book.id,/^[a-f0-9]{32}$/)
  assert.deepEqual(bytes,envelope({schema:1,id:book.id,base,ops:operations(actions)}))
  checkText(await download(p,false,15,'scores'),book.id)
  await storage(p,'exported')
  await p.close()

  const q = await fresh(context)
  await rejectBad(q,bytes,book)
  phase('s05-resume')
  await fill(q,'#title','临时设置')
  await choose(q,bytes)
  await confirm(q,new RegExp(book.id),false)
  assert.equal(await q.locator('#title').inputValue(),'临时设置')
  await choose(q,bytes)
  await confirm(q,/8 个回合 · 修订 15 · 暂记 15∶12/)
  await state(q,15,[15,12],moved)
  assert.equal(await text(q,'#row1 .memo'),note)
  assert.ok(await q.locator('#open').isHidden())
  await q.locator('#file').setInputFiles(fileInput(envelope({...book,id:'f'.repeat(32),ops:[]})))
  await state(q,15,[15,12],moved)
  assert.ok(await q.locator('#redo').isEnabled())
  await click(q,'#undo')
  await confirm(q,/#2 训练.*#2 乙得分/s)
  await state(q,16,[15,13],moved)
  await details(q,'99:59:59.998','99:59:59.999','尾端')
  await click(q,choice('B'))
  await state(q,17,[15,14],[...moved,17])
  assert.ok(await q.locator('#redo').isDisabled())
  const branch = await download(q,true,17,'branch')
  assert.deepEqual(branch,envelope({...book,ops:operations([...actions,{type:'undo'},
    {type:'add',entry:entry('B',359999998,359999999,'尾端')}])}))
  await q.close()
  const r = await fresh(context)
  await choose(r,branch)
  await confirm(r,new RegExp(book.id))
  await state(r,17,[15,14],[...moved,17])
  await contains(r,'#row17',/99:59:59.998 – 99:59:59.999/)
  assert.ok(await r.locator('#redo').isDisabled())
  await storage(r,'reopened')
  done('s03')
  done('s05')
  return {r,branch}
}

let expectedLeave
async function limits(context, p, bytes) {
  phase('s06-busy')
  // Two DOM activations in the same turn, while the real JSON digest is pending.
  const copy = await download(p,true,17,'busy',() => p.evaluate(() => {
    document.querySelector('#download').click()
    if (!document.querySelector('main').inert) throw new Error('expected a busy workspace')
    document.querySelector('#export').click()
    document.querySelector('[data-choice=A]').click()
  }))
  assert.deepEqual(copy,bytes)
  await state(p,17,[15,14],[...moved,17])
  // Inject a rejected browser API promise. Restore the native API before retrying.
  await p.evaluate(async () => {
    const proto = Object.getPrototypeOf(crypto.subtle)
    const previous = proto.digest
    try {
      proto.digest = async () => { throw new Error('synthetic rejection') }
      document.querySelector('#download').click()
      const deadline = performance.now() + 3000
      while (document.querySelector('main').inert) {
        if (performance.now() > deadline) throw new Error('workspace remained busy')
        await new Promise(requestAnimationFrame)
      }
    } finally { proto.digest = previous }
  })
  await contains(p,'#status',/无法导出/)
  assert.deepEqual(await download(p,true,17,'retry'),bytes)
  assert.equal(report.downloads,5)
  expectedLeave = p
  const [prompt] = await Promise.all([p.waitForEvent('dialog'),p.close({runBeforeUnload:true})])
  assert.equal(prompt.type(),'beforeunload')
  expectedLeave = undefined
  await state(p,17,[15,14],[...moved,17])
  await p.close()

  phase('s06-limits')
  const many = Array.from({length:256}, () => ({type:'add',entry:entry('pending')}))
  for (const n of [256,1024]) {
    if (n === 1024) for (let i=256;i<1024;i++)
      many.push({type:'edit',id:1,entry:entry(i%2 ? 'training' : 'let')})
    const full = envelope({schema:1,id:'a'.repeat(32),base,ops:operations(many)})
    const q = await fresh(context)
    await choose(q,full)
    await confirm(q,/256 个回合/)
    await state(q,n,[13,11])
    assert.equal(await q.locator('#rows li').count(),256)
    assert.equal(await q.locator('#quick button:disabled').count(),6)
    for (const selector of ['#configure','#undo',rowControl(1,'edit')])
      assert.equal(await q.locator(selector).isDisabled(),n === 1024)
    await contains(q,'#entryHint',new RegExp('已达 ' + n))
    assert.deepEqual(await download(q,true,n,'limit-' + n),full)
    await storage(q,'limit-' + n)
    await q.close()
  }
  done('s06')
}

async function keyboard(context, scaled) {
  phase(scaled ? 's07-2x' : 's07-keyboard')
  const p = await fresh(context)
  if (!scaled) await p.setViewportSize({width:320,height:480})
  await start(p,{...base,title:'W'.repeat(48)})
  await focused(p,'#heading')
  const key = value => p.keyboard.press(value)
  for (const selector of ['#configure','#export','#download',choice('A')]) {
    await key('Tab')
    await focused(p,selector)
  }
  await p.keyboard.down('Enter')
  await p.keyboard.down('Enter')
  await p.keyboard.up('Enter')
  await state(p,1,[14,11],[1])
  await details(p,'','','M'.repeat(120))
  await click(p,choice('A'))
  await state(p,2,[15,11],[1,2])
  const name = scaled ? '640x400-2x' : '320-long'
  await shot(p,name)
  await layout(p,name)
  await p.locator('#undo').scrollIntoViewIfNeeded()
  await p.locator('#undo').press('Enter')
  await focused(p,'#no')
  await shot(p,name + '-dialog',false)
  await layout(p,name + '-dialog')
  await contains(p,'#scoreImpact',/暂记 15∶11 → 暂记 14∶11/)
  const visible = () => p.locator('#scoreImpact').evaluate(el => {
    const rect = el.getBoundingClientRect()
    return rect.height > 0 && rect.top >= 0 && rect.bottom <= innerHeight &&
      el.contains(document.elementFromPoint(rect.left + rect.width / 2, rect.top + rect.height / 2))
  })
  assert.ok(await visible())
  const changes = p.locator('#impactText')
  assert.ok(await p.locator('#scrollHint').isVisible())
  assert.ok(await changes.evaluate(el => el.scrollTop === 0 && el.clientHeight < el.scrollHeight))
  await key('Shift+Tab')
  await focused(p,'#impactText')
  await key('End')
  await p.waitForFunction(() => {
    const el = document.querySelector('#impactText')
    return el.scrollTop > 0 && el.scrollHeight - el.scrollTop - el.clientHeight <= 1
  })
  assert.ok(await visible())
  await shot(p,name + '-end',false)
  await key('Escape')
  await waitIdle(p)
  await focused(p,'#undo')
  await state(p,2,[15,11],[1,2])
  await key('Enter')
  await focused(p,'#no')
  assert.equal(await changes.evaluate(el => el.scrollTop),0)
  assert.ok(await visible())
  await key('Tab')
  await focused(p,'#yes')
  await key('Enter')
  await state(p,3,[14,11],[1])
  await focused(p,'#status')
  await storage(p,name)
  await p.close()
}

async function run(browser,scaled) {
  const context = await browser.newContext({offline:true,serviceWorkers:'block',acceptDownloads:true,
    reducedMotion:'reduce',deviceScaleFactor:scaled ? 2 : 1,
    viewport:scaled ? {width:640,height:400} : {width:1280,height:800}})
  context.setDefaultTimeout(6000)
  const allowed = request => request.url() === url && request.resourceType() === 'document'
  const flag = kind => report.errors.push({phase:report.phase,kind})
  await context.route('**/*', route => {
    if (allowed(route.request())) return route.continue()
    flag('blocked resource')
    return route.abort()
  })
  context.on('request',req => allowed(req) ? report.documents++ : flag('unexpected ' + req.resourceType()))
  context.on('page',p => {
    p.on('pageerror',e => flag('script ' + e.name))
    p.on('console',msg => { if (msg.type() === 'error') flag('console error') })
    for (const event of ['worker','crash','websocket','popup']) p.on(event,() => flag(event))
    p.on('dialog',d => {
      if (p !== expectedLeave || d.type() !== 'beforeunload') flag('unexpected dialog')
      return d.dismiss()
    })
    p.on('download',() => report.downloads++)
  })
  try {
    if (!scaled) {
      await oversized(context)
      await multiline(context)
      await rules(context)
      const p = await fresh(context)
      await record(p)
      const {r,branch} = await roundTrip(context,p)
      await limits(context,r,branch)
    }
    await keyboard(context,scaled)
    assert.equal(context.pages().length,0)
  } catch (error) {
    const current = context.pages().at(-1)
    if (current) await shot(current,'failure',false).catch(() => {})
    throw error
  } finally { await context.close() }
}

async function main() {
  assert.equal(process.argv.length,3)
  const version = process.argv[2]
  assert.equal(version.length,12)
  assert.match(version,/^[a-f0-9]{12}$/)
  const area = directory(directory(root,'.local',true),'112a',true)
  folder = fs.mkdtempSync(path.join(area,'tmp'))
  console.log(path.basename(folder))
  const temp = directory(folder,'tmp',true)
  for (const key of ['TEMP','TMP','TMPDIR']) process.env[key] = temp
  report.build = checkBuild(version)
  url = pathToFileURL(path.join(root,'out','scorebook',version,html)).href
  phase('launch')
  const runtime = path.join(os.homedir(),'.cache/codex-runtimes/codex-primary-runtime/dependencies/node')
  const modulePath = require.resolve('playwright/package.json',{paths:[root,runtime]})
  const {chromium} = require(path.dirname(modulePath))
  report.node = process.version
  report.playwright = require(modulePath).version
  const browser = await chromium.launch({channel:'chrome',headless:true,downloadsPath:directory(folder,'downloads',true),
    args:['--disable-background-networking','--disable-component-update','--disable-sync','--disable-extensions']})
  try {
    report.chrome = browser.version()
    await run(browser,false)
    await run(browser,true)
  } finally { await browser.close() }
  done('s07')
  phase('verify')
  assert.equal(report.documents,report.opened)
  assert.equal(report.downloads,7)
  assert.deepEqual(checkBuild(version),report.build)
  for (const [name,info] of Object.entries(report.files))
    assert.equal(sha(readFile(path.join(folder,name))),info.sha256)
  report.cases.sort()
  assert.deepEqual(report.cases,['s01','s02','s03','s04','s05','s06','s07'])
  phase('complete')
  report.passed = true
}

main().catch(error => {
  report.failure = {name:error.name,code:error.code || null}
  if (folder) fs.writeFileSync(path.join(folder,'failure.log'),String(error.stack),{flag:'wx'})
  console.error('112A failure',report.phase,error.name)
  process.exitCode = 1
}).finally(() => {
  if (!folder) return
  const data = JSON.stringify(report,null,2)+'\n'
  fs.writeFileSync(path.join(folder,'result.json'),data,{flag:'wx'})
  console.log(report.phase,sha(data))
})

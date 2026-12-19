// TEST-115A t02–07. Run against an existing offline guide with a fresh Chrome profile.
'use strict'
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const {createHash} = require('node:crypto')
const {pathToFileURL} = require('node:url')

const root = path.resolve(__dirname, '../..')
const sha = bytes => createHash('sha256').update(bytes).digest('hex')
const filename = '羽迹-技术库.html'
const baseline = 'docs/06-测试与验收/D3-冻结清单.json'
const product = '羽迹-v1.1-产品设计.html'
const design = '羽迹-v1.1-技术设计.html'
const all = '全部'
const categories = {后场技术:18, 步法:16, 发接发:5, 网前技术:14, 中场技术:4, 反手技术:7, 进阶技战术:9}
const tiers = {自动候选:42, 需复核:25, 仅教学:6}
const report = {task:'115A', passed:false, phase:'inputs', cases:[], files:{}, exports:[], layouts:[], errors:[]}
let folder

function directory(parent, name, create = false) {
  const dir = path.join(parent, name)
  if (create && !fs.existsSync(dir)) fs.mkdirSync(dir)
  assert.ok(fs.lstatSync(dir).isDirectory() && fs.realpathSync.native(dir) === dir, name)
  return dir
}

function read(name) {
  const parts = name.split('/')
  const file = parts.pop()
  const dir = parts.reduce((p,n) => directory(p,n),root)
  const full = path.join(dir,file)
  assert.ok(fs.lstatSync(full).isFile() && fs.realpathSync.native(full) === full, name)
  return fs.readFileSync(full)
}

function canonical(obj) {
  return JSON.stringify(obj, (_,v) => v && typeof v === 'object' && !Array.isArray(v)
    ? Object.fromEntries(Object.keys(v).sort().map(k => [k,v[k]])) : v)
}

function checkBuild(version) {
  const dir = 'out/guide/' + version + '/'
  const raw = read(dir + 'manifest.json')
  const {build,...m} = JSON.parse(raw)
  assert.equal(build, version)
  assert.equal(sha(canonical(m)).slice(0,12), version)
  assert.equal(m.html, filename)
  assert.equal(m.count,73)
  assert.deepEqual(m.categories,categories)
  assert.deepEqual(m.tiers,tiers)
  const inputs = [baseline,product,design,'tools/build_guide.py','src/core/rl_files.py',
    ...['guide.css','guide.js','index.html'].map(n => 'components/rl_guide/'+n)]
  assert.deepEqual(m.inputs, Object.fromEntries(inputs.map(p => [p,sha(read(p))])))
  assert.equal(m.inputs[baseline],'25a3051ca0f27eed734686b2dd6df531d057b4323aa6e57dfb3b6e1bc2b65f16')
  const frozen = JSON.parse(read(baseline)).frozen
  for (const name of [product,design]) assert.equal(m.inputs[name],frozen[name])
  assert.equal(sha(read(dir+filename)),m.sha256)
  return {build,manifest:sha(raw),script:sha(read('tests/guide/browser.cjs')),...m}
}

// D3 has one complete JSON value per declaration. Never execute the design page.
function sourceRows() {
  const lines = read(product).toString('utf8').split(/\r?\n/u)
  function value(prefix) {
    const matches = lines.filter(line => line.includes(prefix))
    assert.equal(matches.length,1)
    return JSON.parse(matches[0].split(prefix)[1])
  }
  const data = value('const skills=window.coachData=')
  const meta = value('const evidence11=')
  assert.equal(data.length,73)
  assert.deepEqual(data.map(x => x.name),Object.keys(meta))
  const rows = data.map((row,i) => {
    const [id,tier,need] = meta[row.name]
    assert.equal(id,'T'+String(i+1).padStart(2,'0'))
    return {id,tier,need,...row}
  })
  for (const [field,groups] of [['cat',categories],['tier',tiers]]) {
    for (const [key,n] of Object.entries(groups)) assert.equal(rows.filter(r => r[field]===key).length,n)
  }
  assert.deepEqual(rows.filter(r => r.tier==='仅教学').map(r => r.id),['T53','T65','T67','T71','T72','T73'])
  return rows
}

function save(name,bytes) {
  fs.writeFileSync(path.join(folder,name),bytes,{flag:'wx'})
  report.files[name] = {sha256:sha(bytes),bytes:bytes.length}
}

function fields(text,row) {
  for (const [field,value] of Object.entries(row)) {
    assert.ok(text.includes(value),row.id+' missing '+field)
  }
}

async function download(page,selector,rows,name,records=report.exports) {
  const [file] = await Promise.all([page.waitForEvent('download'),page.locator(selector).click()])
  const expected = selector==='#exportCurrent' ? '羽迹-'+rows[0].id+'.txt' : '羽迹-教学收藏.txt'
  assert.equal(file.suggestedFilename(),expected)
  assert.equal(await file.failure(),null)
  const local = await file.path()
  assert.equal(path.dirname(local),path.join(folder,'downloads'))
  const bytes = fs.readFileSync(local)
  save(name+'.txt',bytes)
  assert.deepEqual([...bytes.subarray(0,3)],[239,187,191])
  const text = new TextDecoder('utf-8',{fatal:true}).decode(bytes)
  assert.equal(/[\uFEFF\u0000]|(?<!\r)\n|\r(?!\n)/u.test(text),false)
  assert.doesNotMatch(text,/示例比分|个人趋势|已自动识别|file:\/\/|[A-Za-z]:\\/u)
  const starts = [...text.matchAll(/^(T\d\d) · ([^\r\n]+)$/gmu)]
  assert.deepEqual(starts.map(m => [m[1],m[2]]),rows.map(r => [r.id,r.name]))
  rows.forEach((row,i) => {
    const section = text.slice(starts[i].index,starts[i+1]?.index)
    fields(section,row)
    if (i+1<rows.length) assert.ok(section.endsWith('\r\n\r\n'))
  })
  records.push({name,filename:expected,count:rows.length})
}

async function storage(page,label) {
  const counts = await page.evaluate(async () => [
    localStorage.length,sessionStorage.length,(await indexedDB.databases()).length,
    'caches' in self ? (await caches.keys()).length : 0,window.name.length,
    performance.getEntriesByType('resource').filter(e => !e.name.startsWith('blob:')).length
  ])
  assert.deepEqual(counts,[0,0,0,0,0,0],label)
  assert.deepEqual(await page.context().cookies(),[])
  report.cases.push('storage-'+label)
}

async function shot(page,name,fullPage=false) {
  save(name+'.png',await page.screenshot({fullPage,animations:'disabled',caret:'hide'}))
}

async function focused(page,selector) {
  await page.waitForFunction(s => {
    const el = document.activeElement
    if (!el.matches(s)) return false
    const r = el.getBoundingClientRect()
    const x = (r.right + r.left) / 2, y = (r.bottom + r.top) / 2
    return el.contains(document.elementFromPoint(x,y))
  },selector,{timeout:2000})
}

async function notice(page,label,records=(report.notices ||= [])) {
  const result = await page.evaluate(() => {
    const dialog = document.querySelector('dialog[open]')
    const scope = dialog || document.body
    const msg = document.querySelector(dialog?'#savedMessage':'#message')
    const box = msg.getBoundingClientRect()
    const hits = new Set()
    function test(rect,node) {
      let x = Math.max(0,box.left,rect.left), y = Math.max(0,box.top,rect.top)
      let right = Math.min(innerWidth,box.right,rect.right), bottom = Math.min(innerHeight,box.bottom,rect.bottom)
      for (let p = node;p;p=p.parentElement) {
        const css = getComputedStyle(p)
        const b = p.getBoundingClientRect()
        if (css.overflowX!=='visible') {
          x = Math.max(x,b.left)
          right = Math.min(right,b.right)
        }
        if (css.overflowY!=='visible') {
          y = Math.max(y,b.top)
          bottom = Math.min(bottom,b.bottom)
        }
      }
      if (right-x>1 && bottom-y>1) hits.add(node.id||node.tagName)
    }
    if (box.width && box.height) {
      for (const el of scope.querySelectorAll('button,input,select')) test(el.getBoundingClientRect(),el)
      const walker = document.createTreeWalker(scope,NodeFilter.SHOW_TEXT)
      const range = document.createRange()
      while (walker.nextNode()) {
        const text = walker.currentNode
        if (!text.data.trim() || msg.contains(text) || !text.parentElement.checkVisibility()) continue
        range.selectNodeContents(text)
        for (const r of range.getClientRects()) test(r,text.parentElement)
      }
    }
    const x = (box.left+box.right)/2
    const visible = box.width>0 && box.height>0 && msg.checkVisibility() &&
      box.left>=0 && box.top>=0 && box.bottom<=innerHeight && box.right<=innerWidth &&
      [box.top+2,(box.top+box.bottom)/2,box.bottom-2].every(y=>msg.contains(document.elementFromPoint(x,y)))
    return {visible,hits:[...hits],top:box.top,bottom:box.bottom,text:msg.textContent}
  })
  records.push({label,...result})
  assert.deepEqual(result.hits,[],label)
  if (label==='confirm') {
    assert.equal(result.text,'')
    assert.equal(result.bottom-result.top,0)
  } else {
    assert.ok(result.text.trim() && result.visible,label)
  }
  return result.text
}

async function layout(page,label) {
  const sample = await page.evaluate(() => {
    const {clientWidth,scrollWidth} = document.documentElement
    const dialog = document.querySelector('dialog[open]')
    const scope = dialog || document
    const items = [...scope.querySelectorAll('button,input,select,h2,#cue,#fields p,#caution,#matches')]
      .filter(el => el.getClientRects().length && el.checkVisibility())
    const clipped = items.filter(el =>
      (el.tagName!=='INPUT' && el.scrollWidth>el.clientWidth+1) || el.scrollHeight>el.clientHeight+1)
    const overlaps = []
    // Items scrolled out of the results pane or the collection must not
    // produce false overlap reports against the fixed controls above them.
    function box(el) {
      const r = el.getBoundingClientRect()
      const pane = el.closest('#results,#savedList')
      if (!pane) return r
      const bound = pane.getBoundingClientRect()
      return {left:r.left,right:r.right,top:Math.max(r.top,bound.top),bottom:Math.min(r.bottom,bound.bottom)}
    }
    const buttons = items.filter(el => el.matches('button,input,select'))
    for (const [i,a] of buttons.entries()) {
      const r = box(a)
      for (const b of buttons.slice(i+1)) {
        const s = box(b)
        if (Math.min(r.right,s.right)-Math.max(r.left,s.left)>1 &&
            Math.min(r.bottom,s.bottom)-Math.max(r.top,s.top)>1) {
          overlaps.push([a.id||a.dataset.id,b.id||b.dataset.id])
        }
      }
    }
    return {clientWidth,scrollWidth,clipped:clipped.map(el=>el.id||el.tagName),overlaps}
  })
  report.layouts.push({label,...sample})
  assert.ok(sample.scrollWidth<=sample.clientWidth+1,label)
  assert.deepEqual(sample.clipped,[],label)
  assert.deepEqual(sample.overlaps,[],label)
}

const cat = name => '#categories button[data-cat="'+name+'"]'
const item = id => '#results button[data-id="'+id+'"]'
const saved = id => '#savedList li[data-id="'+id+'"]'
const press = async (page,selector,key='Enter') => {
  const control = page.locator(selector)
  await control.focus()
  await control.press(key)
}

async function current(page,row) {
  const detail = page.locator('#detail')
  assert.equal(await detail.isVisible(),true)
  assert.equal(await detail.getAttribute('data-id'),row.id)
  assert.equal(await page.locator('#title').innerText(),row.name)
  const text = await detail.innerText()
  fields(text,row)
  assert.match(text,/识别规划/u)
  assert.doesNotMatch(text,/已自动识别|已检测到|训练达标率/u)
  if (['T53','T73'].includes(row.id)) {
    const warning = page.locator('#caution')
    assert.equal(await warning.isVisible(),true)
    assert.match(await warning.innerText(),row.id==='T53' ? /待确认|待核/u : /站立|不扑地|不模仿/u)
  }
}

async function results(page,rows,id,category=all,tier=all) {
  assert.equal(await page.locator('#tier').inputValue(),tier)
  assert.equal(await page.locator('#categories [aria-pressed=true]').getAttribute('data-cat'),category)
  assert.equal(Number((await page.locator('#matches').innerText()).match(/\d+/u)?.[0]),rows.length)
  const ids = await page.locator('#results button[data-id]').evaluateAll(nodes => nodes.map(n=>n.dataset.id))
  assert.deepEqual(ids,rows.map(r=>r.id))
  assert.equal(await page.locator('#reset').isVisible(),!rows.length)
  if (rows.length) {
    assert.equal(await page.locator('#results [aria-current=true]').getAttribute('data-id'),id)
    await current(page,rows.find(r=>r.id===id))
  } else {
    for (const control of ['#detail','#save','#exportCurrent']) {
      assert.equal(await page.locator(control).isVisible(),false,control)
    }
  }
}

async function savedList(page,ids) {
  const active = page.locator('#savedDialog')
  assert.equal(await active.evaluate(d => d instanceof HTMLDialogElement && d.matches(':modal')),true)
  assert.match(await active.innerText(),/刷新.*清空/u)
  assert.equal(await page.locator('#savedCount').innerText(),String(ids.length))
  assert.deepEqual(await page.locator('#savedList li').evaluateAll(nodes=>nodes.map(n=>n.dataset.id)),ids)
  assert.equal(await page.locator('#exportSaved').isEnabled(),ids.length>0)
}

async function printing(page,rows) {
  // Keep the zero-result state while validating the full directory and PDF.
  await page.emulateMedia({media:'print'})
  try {
    assert.equal(await page.locator('main').isVisible(),false)
    const articles = await page.locator('#printDirectory article[data-id]').evaluateAll(nodes =>
      nodes.map(n => ({id:n.dataset.id,text:n.innerText,width:n.clientWidth,height:n.clientHeight,
        visible:n.checkVisibility() && n.scrollWidth<=n.clientWidth+1 && n.scrollHeight<=n.clientHeight+1})))
    assert.deepEqual(articles.map(a=>a.id),rows.map(r=>r.id))
    articles.forEach((a,i) => {
      assert.ok(a.visible && a.width>0 && a.height>0,a.id)
      fields(a.text,rows[i])
    })
    await shot(page,'print')
    const pdf = await page.pdf({format:'A4',printBackground:true,preferCSSPageSize:true})
    save('directory.pdf',pdf)
    assert.equal(pdf.subarray(0,5).toString(),'%PDF-')
    report.print = {items:articles.length,pages:(pdf.toString('latin1').match(/\/Type\s*\/Page\b/gu)||[]).length}
    assert.ok(report.print.pages>1)
  } finally {
    await page.emulateMedia({media:'screen'})
  }
  await results(page,[],null,'后场技术','仅教学')

  // Chrome can keep a print preview open after window.print returns.
  // Use a disposable tab for the real button and never confirm a print job.
  const tab = await page.context().newPage()
  try {
    await tab.goto(page.url())
    assert.equal(await tab.evaluate(()=>navigator.onLine),false)
    await tab.locator('#tier').selectOption('仅教学')
    await results(tab,[],null,'后场技术','仅教学')
    await tab.evaluate(() => {
      const events = window.__guidePrintEvents = {click:0,call:0,beforeprint:0}
      document.querySelector('#printAll').addEventListener('click',event => {
        if (event.isTrusted) events.click++
      },true)
      window.addEventListener('beforeprint',event => {
        if (event.isTrusted) events.beforeprint++
      })
      const original = window.print
      window.print = function() {
        events.call++
        return original.call(window)
      }
    })
    await press(tab,'#printAll')
    try {
      await tab.waitForFunction(()=>window.__guidePrintEvents.beforeprint>0,null,{polling:50})
    } finally {
      report.print.events = await tab.evaluate(()=>window.__guidePrintEvents)
    }
    assert.deepEqual(report.print.events,{click:1,call:1,beforeprint:1})
  } finally {
    await tab.close()
    await page.bringToFront()
  }
  await results(page,[],null,'后场技术','仅教学')
}

async function searchChecks(page,rows) {
  const first = rows.slice(0,18)
  const search = page.locator('#search')
  const tier = page.locator('#tier')
  await results(page,first,'T01','后场技术')
  assert.equal(await page.locator('#savedCount').innerText(),'0')
  assert.equal(await page.locator('#printDirectory').isVisible(),false)
  assert.equal(await page.locator('#categories button').count(),8)
  for (const [name,n] of Object.entries({...categories,[all]:73})) {
    const button = page.locator(cat(name))
    assert.match(await button.innerText(),new RegExp('\\b'+n+'\\b','u'))
    await button.click()
    const expected = rows.filter(r=>name===all || r.cat===name)
    const selected = name===all ? 'T65' : expected[0].id
    await results(page,expected,selected,name)
  }
  for (const id of ['T28','T53','T73']) {
    await search.fill(id.toLowerCase())
    await focused(page,'#search')
    await results(page,rows.filter(r=>r.id===id),id)
    if (id!=='T28') await shot(page,id,true)
  }
  for (const phrase of ['   ','\u3000t0  直线   后场','底线   前上方','t01 同侧 纵深']) {
    const words = phrase.toLowerCase().trim().split(/\s+/u)
    const matches = rows.filter(r=>words.every(w=>Object.values(r).some(s=>s.toLowerCase().includes(w))))
    await search.fill(phrase)
    await focused(page,'#search')
    await results(page,matches,phrase.trim() ? matches[0].id : 'T73')
  }
  await search.fill('直线')
  await tier.selectOption('需复核')
  const matches = rows.filter(r=>r.tier==='需复核' && Object.values(r).some(s=>s.includes('直线')))
  await results(page,matches,matches[0].id,all,'需复核')
  assert.equal(await search.inputValue(),'直线')
  await page.locator(cat('中场技术')).click()
  assert.equal(await search.inputValue(),'')
  await results(page,[],null,'中场技术','需复核')
  await press(page,'#reset')
  await results(page,first,'T01','后场技术')
  for (const query of ['后场技术高远球','<em id="guideInjected">T01</em>','超'.repeat(16384)]) {
    await search.fill(query)
    await results(page,[],null)
    assert.equal(await page.locator('#guideInjected').count(),0)
  }
  await search.fill('')
  await results(page,rows,'T01')
  await press(page,item('T05'),'Space')
  await focused(page,item('T05'))
  await current(page,rows[4])
  report.cases.push('t02-search','t05-tiers')
}

async function collection(page,rows) {
  const [a,b,c] = [rows[60],rows[72],rows[52]]
  const jump = id => saved(id)+' [data-jump]'
  const remove = id => saved(id)+' [data-remove]'
  await press(page,'#openSaved')
  await savedList(page,[])
  await page.keyboard.press('Escape')
  await focused(page,'#openSaved')
  await press(page,item(a.id))
  await current(page,a)
  await download(page,'#exportCurrent',[a],'one')
  for (const state of [true,false,true]) {
    await press(page,'#save','Space')
    await notice(page,'save')
    assert.equal(await page.locator('#save').getAttribute('aria-pressed'),String(state))
    assert.equal(await page.locator('#savedCount').innerText(),state?'1':'0')
  }
  for (const row of [b,c]) {
    await page.locator(item(row.id)).click()
    await press(page,'#save')
  }
  await page.locator(cat('后场技术')).click()
  await page.locator('#tier').selectOption('仅教学')
  await results(page,[],null,'后场技术','仅教学')
  await shot(page,'empty')
  await printing(page,rows)
  await press(page,'#openSaved')
  await savedList(page,[a.id,b.id,c.id])
  await shot(page,'saved')
  await download(page,'#exportSaved',[a,b,c],'three')
  await press(page,remove(b.id))
  await savedList(page,[a.id,c.id])
  await focused(page,saved(c.id)+' button')
  await press(page,remove(c.id))
  await focused(page,saved(a.id)+' button')
  await press(page,jump(a.id))
  await results(page,rows.filter(r=>r.cat===a.cat),a.id,a.cat)
  assert.equal(await page.locator('#save').getAttribute('aria-pressed'),'true')
  await page.locator('#search').fill('t53')
  await press(page,'#save')
  await page.locator('#search').fill('t73')
  await press(page,'#save')
  await press(page,'#openSaved')
  await savedList(page,[a.id,c.id,b.id])
  await press(page,jump(c.id))
  await results(page,rows.filter(r=>r.cat===c.cat),c.id,c.cat)
  assert.equal(await page.locator('#search').inputValue(),'')
  await page.locator(cat('中场技术')).click()
  await page.locator('#tier').selectOption('需复核')
  await results(page,[],null,'中场技术','需复核')
  await press(page,'#openSaved')
  await press(page,'#clearSaved')
  await press(page,'#cancelClear')
  await savedList(page,[a.id,c.id,b.id])
  await press(page,'#clearSaved')
  await press(page,'#confirmClear')
  await savedList(page,[])
  await focused(page,'#closeSaved')
  await press(page,'#closeSaved')
  await focused(page,'#openSaved')
  await press(page,'#reset')
  report.cases.push('t03-collection','t06-print')
}

async function allItems(page,rows) {
  await page.locator(cat(all)).click()
  for (const [i,r] of rows.entries()) {
    const button = page.locator(item(r.id))
    await button.click()
    await focused(page,item(r.id))
    await current(page,r)
    const toggle = page.locator('#save')
    assert.equal(await toggle.getAttribute('aria-pressed'),'false')
    await toggle.click()
    assert.equal(await toggle.getAttribute('aria-pressed'),'true')
    assert.equal(await page.locator('#savedCount').innerText(),String(i+1))
  }
  await page.locator('#openSaved').click()
  await savedList(page,rows.map(r=>r.id))
  await download(page,'#exportSaved',rows,'all')
  await press(page,'#closeSaved')
  report.cases.push('t04-73-details-and-downloads')
}

async function narrowDialog(page,rows) {
  await page.setViewportSize({width:320,height:400})
  await press(page,'#openSaved')
  await savedList(page,rows.map(r=>r.id))
  await page.locator('#savedList button[data-remove]').last().focus()
  await page.keyboard.press('Enter')
  await notice(page,'remove')
  await focused(page,saved('T72')+' button')
  await savedList(page,rows.slice(0,-1).map(r=>r.id))
  await shot(page,'short-dialog')
  await layout(page,'short-dialog')
  await press(page,'#clearSaved')
  await shot(page,'short-confirm')
  await notice(page,'confirm')
  await focused(page,'#confirmation button')
  await press(page,'#cancelClear')
  await focused(page,'#clearSaved')
  await page.keyboard.press('Escape')
  await focused(page,'#openSaved')
  await storage(page,'with-saved')
}

async function sizes(page,rows) {
  for (const [width,height] of [[1440,900],[1280,720],[830,768],[390,844],[320,400]]) {
    const label = width+'x'+height
    await page.setViewportSize({width,height})
    await page.reload()
    await current(page,rows[0])
    assert.equal(await page.locator('#savedCount').innerText(),'0')
    assert.equal(await page.locator('#search').inputValue(),'')
    await shot(page,label)
    await layout(page,label)
    const picker = page.locator('#picker')
    assert.equal(await picker.isVisible(),width<=760)
    assert.equal(await page.locator('#results').isVisible(),width>760)
    await page.locator(cat(all)).click()
    if (width<=760) {
      assert.deepEqual(await picker.locator('option').evaluateAll(nodes=>nodes.map(n=>n.value)),rows.map(r=>r.id))
      await picker.selectOption('T73')
      await focused(page,'#title')
    } else {
      await page.locator(item('T73')).click()
    }
    await current(page,rows[72])
    await page.locator('#save').click()
    await notice(page,'save-'+label)
    await shot(page,'long-'+label,true)
    await layout(page,'long-'+label)
    await page.locator('#openSaved').click()
    await savedList(page,['T73'])
    await press(page,saved('T73')+' [data-remove]')
    await focused(page,'#closeSaved')
    await savedList(page,[])
    await press(page,'#closeSaved')
    await page.locator('#search').fill('T53')
    await current(page,rows[52])
    await page.locator('#search').fill('T00')
    await page.locator('#reset').click()
    await current(page,rows[0])
  }
  report.cases.push('t06-viewports','t07-reload')
}

async function keyboard(page) {
  await page.setViewportSize({width:1280,height:800})
  await page.reload()
  const targets = ['printAll','openSaved','search','tier','save','exportCurrent']
  const seen = new Set()
  for (let i=0;i<60 && seen.size<targets.length;i++) {
    await page.keyboard.press('Tab')
    const id = await page.evaluate(()=>document.activeElement.id)
    if (targets.includes(id)) {
      seen.add(id)
      await focused(page,'#'+id)
    }
  }
  assert.equal(seen.size,targets.length)
  const dimensions = () => page.evaluate(()=>[innerWidth,innerHeight,devicePixelRatio])
  const before = await dimensions()
  await page.keyboard.press('Control+=')
  const after = await dimensions()
  await layout(page,'keyboard-zoom')
  await page.keyboard.press('Control+0')
  // Some headless Chrome builds ignore browser shortcuts. Report the actual
  // dimensions separately from the equivalent reduced CSS viewport below.
  report.zoom = {before,after,changed:canonical(before)!==canonical(after)}
  report.cases.push('t06-tab')
}

// Capture the state without moving focus or scrolling the target into view.
async function inView(page,record,name,focus,other) {
  const snapshot = await page.evaluate(async selectors => {
    await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))
    const bounds = selectors.map(selector => {
      const node = document.querySelector(selector)
      const b = node.getBoundingClientRect()
      const x = (b.left+b.right)/2
      const hit = [b.top+2,(b.top+b.bottom)/2,b.bottom-2].every(y=>node.contains(document.elementFromPoint(x,y)))
      const inside = b.width>0 && b.height>0 && b.top>=0 && b.left>=0 && b.bottom<=innerHeight && b.right<=innerWidth
      return {selector,top:b.top,bottom:b.bottom,hit,inside,focused:node===document.activeElement}
    })
    return {width:innerWidth,height:innerHeight,bounds}
  },[focus,other])
  record[name] = snapshot
  await shot(page,name)
  assert.ok(snapshot.bounds[0].focused,name+' lost focus')
  for (const box of snapshot.bounds) assert.ok(box.inside && box.hit,name+' '+box.selector)
}

async function breakpointChecks(page,url,rows,{bug116,bug117}) {
  const narrow = {width:320,height:400}
  const compact = {width:640,height:400}
  const short = {width:830,height:400}
  const wide = {width:830,height:768}
  const start = async size => {
    // Do not restore the scroll position of a preceding case by reloading it.
    await page.goto('about:blank')
    await page.setViewportSize(size)
    await page.goto(url)
    assert.equal(await page.evaluate(()=>navigator.onLine),false)
    await results(page,rows.slice(0,18),'T01','后场技术')
  }
  report.phase = 'bug116-short'
  await start(narrow)
  await page.locator(cat(all)).click()
  await page.locator('#picker').selectOption('T73')
  await focused(page,'#title')
  await page.setViewportSize(short)
  await inView(page,bug116,'short','#title',item('T73'))
  await results(page,rows,'T73')
  assert.equal(await page.locator('#picker').inputValue(),'T73')
  report.cases.push('bug116-short')

  report.phase = 'bug117'
  const cross = async (name,size,id,selector) => {
    await page.setViewportSize(size)
    await inView(page,bug117,name,selector,'#title')
    await results(page,rows.slice(0,18),id,'后场技术')
    assert.equal(await page.locator('#picker').inputValue(),id)
    assert.equal(await page.locator('#picker').isVisible(),size.width<=760)
  }
  await start(short)
  await page.locator('#tier').focus()
  for (let i=0;i<18;i++) await page.keyboard.press('Tab')
  await focused(page,item('T18'))
  await page.keyboard.press('Enter')
  await focused(page,item('T18'))
  await cross('rowToPicker',compact,'T18','#picker')
  await page.keyboard.press('Tab')
  await focused(page,'#exportCurrent')
  await page.keyboard.press('Shift+Tab')
  await focused(page,'#picker')
  await cross('rowReturn',short,'T18',item('T18'))
  await cross('rowSameLayout',wide,'T18',item('T18'))
  await page.keyboard.press('Tab')
  await focused(page,'#exportCurrent')
  report.cases.push('bug117-row')

  await start(narrow)
  await page.locator('#tier').focus()
  await page.keyboard.press('Tab')
  await focused(page,'#picker')
  await cross('pickerToRow',wide,'T01',item('T01'))
  await page.keyboard.press('Tab')
  await focused(page,item('T02'))
  await page.keyboard.press('Shift+Tab')
  await focused(page,item('T01'))
  await cross('pickerReturn',narrow,'T01','#picker')
  await page.keyboard.press('Tab')
  await focused(page,'#exportCurrent')
  report.cases.push('bug117-picker')

  // A previously focused directory must not reclaim focus from a filter or modal.
  await page.locator('#save').click()
  await page.locator('#tier').selectOption('仅教学')
  await page.locator('#search').fill('t73')
  await focused(page,'#search')
  await page.setViewportSize(wide)
  await inView(page,bug117,'searchRetained','#search','#tier')
  assert.equal(await page.locator('#search').inputValue(),'t73')
  await results(page,[rows[72]],'T73',all,'仅教学')
  await page.locator('#openSaved').click()
  await focused(page,'#closeSaved')
  await page.setViewportSize(narrow)
  await inView(page,bug117,'dialogRetained','#closeSaved','#exportSaved')
  await savedList(page,['T01'])
  await page.keyboard.press('Escape')
  await focused(page,'#openSaved')
  await results(page,[rows[72]],'T73',all,'仅教学')
  assert.equal(await page.locator('#search').inputValue(),'t73')
  report.cases.push('bug117-other-focus')
}

async function regressions(page,url,rows,checks) {
  const {bug113,bug114,bug115,bug116} = checks
  const narrow = {width:320,height:400}
  report.phase = 'bug113'
  await page.setViewportSize(narrow)
  await page.goto(url)
  await page.locator('#tier').selectOption('仅教学')
  await page.locator('#search').fill('T73')
  await results(page,[rows[72]],'T73',all,'仅教学')
  await page.locator('#save').click()
  assert.equal(await page.locator('#savedCount').innerText(),'1')
  await page.goto('about:blank')
  await page.goBack()
  assert.equal(page.url(),url)
  await shot(page,'back')
  bug113.back = await page.evaluate(() => {
    const el = id => document.getElementById(id)
    return {search:el('search').value,tier:el('tier').value,picker:el('picker').value,
      detail:el('detail').dataset.id,saved:el('savedCount').textContent,online:navigator.onLine}
  })
  assert.deepEqual(bug113.back,{search:'',tier:all,picker:'T01',detail:'T01',saved:'0',online:false})
  await results(page,rows.slice(0,18),'T01','后场技术')
  await page.locator('#openSaved').click()
  await savedList(page,[])
  await page.keyboard.press('Escape')
  report.cases.push('bug113-history')

  report.phase = 'bug114'
  await page.setViewportSize({width:830,height:400})
  await page.reload()
  await page.locator('#tier').focus()
  for (let i=0;i<18;i++) await page.keyboard.press('Tab')
  await focused(page,item('T18'))
  await page.keyboard.press('Enter')
  await inView(page,bug114,'enter',item('T18'),'#title')
  await results(page,rows.slice(0,18),'T18','后场技术')
  await page.keyboard.press('Tab')
  await focused(page,'#exportCurrent')
  report.cases.push('bug114-enter')

  report.phase = 'bug115'
  await page.setViewportSize(narrow)
  await page.reload()
  await page.locator('#search').fill('T73')
  await results(page,[rows[72]],'T73')
  for (const id of ['exportCurrent','save']) {
    const button = page.locator('#'+id)
    await button.evaluate(node=>node.scrollIntoView({block:'end'}))
    const bottom = await button.evaluate(node=>node.getBoundingClientRect().bottom)
    assert.ok(Math.abs(bottom-narrow.height)<=1,id+' must start at the bottom')
    if (id==='exportCurrent') await download(page,'#'+id,[rows[72]],'edge-T73',bug115.exports)
    else await button.click()
    const text = await notice(page,id,bug115.notices)
    assert.match(text,id==='exportCurrent' ? /导出.*1.*项/u : /加入收藏.*刷新.*导出/u)
    await inView(page,bug115,id,'#'+id,'#message')
  }
  assert.equal(await page.locator('#save').getAttribute('aria-pressed'),'true')
  assert.equal(bug115.downloads,1)
  report.cases.push('bug115-edge')

  report.phase = 'bug116'
  await page.reload()
  await page.locator('#save').click()
  await page.locator(cat(all)).click()
  await page.locator('#picker').selectOption('T73')
  await focused(page,'#title')
  await page.setViewportSize({width:830,height:768})
  await inView(page,bug116,'resize','#title',item('T73'))
  await results(page,rows,'T73')
  assert.equal(await page.locator('#picker').inputValue(),'T73')
  assert.equal(await page.locator('#search').inputValue(),'')
  await page.locator('#openSaved').click()
  await savedList(page,['T01'])
  await storage(page,'after-resize')
  report.cases.push('bug116-resize')
  await breakpointChecks(page,url,rows,checks)
}

async function exercise(browser,url,rows) {
  const context = await browser.newContext({offline:true,serviceWorkers:'block',acceptDownloads:true,
    reducedMotion:'reduce',viewport:{width:1440,height:900}})
  const issues = report.errors
  const allowed = request => request.url()===url && request.resourceType()==='document'
  const flag = name => issues.push({phase:report.phase,kind:name})
  await context.route('**/*',route => {
    if (allowed(route.request())) return route.continue()
    flag('blocked resource')
    return route.abort()
  })
  context.on('request',request=>{ if (!allowed(request)) flag('unexpected '+request.resourceType()) })
  let extra
  context.on('page',p => {
    p.setDefaultTimeout(5000)
    p.on('pageerror',e=>flag('script '+e.name))
    p.on('crash',()=>flag('crash'))
    p.on('console',msg=>{ if (msg.type()==='error') flag('console error') })
    p.on('dialog',dialog=>{flag('unexpected dialog'); return dialog.dismiss()})
    p.on('websocket',()=>flag('websocket'))
    p.on('worker',()=>flag('worker'))
    p.on('popup',()=>flag('popup'))
    p.on('download',()=>{
      if (p===extra) report.regressions.bug115.downloads++
      else report.downloads++
    })
  })
  report.downloads = 0
  try {
    const page = await context.newPage()
    await page.goto(url)
    assert.equal(await page.evaluate(()=>navigator.onLine),false)
    await storage(page,'initial')
    const encoded = await page.locator('#skills').textContent()
    assert.equal(sha(encoded),report.build.data_sha256)
    assert.deepEqual(JSON.parse(encoded),rows)
    await shot(page,'desktop')
    assert.deepEqual(issues,[])
    for (const test of [searchChecks,collection,allItems,narrowDialog,sizes,keyboard]) {
      report.phase = test.name
      await test(page,rows)
      assert.deepEqual(issues,[])
      assert.equal(page.url(),url)
    }
    report.phase = 'reopen'
    await page.locator('#search').fill('T53')
    await page.locator('#save').click()
    await storage(page,'before-close')
    await page.close()
    const again = await context.newPage()
    await again.goto(url)
    await results(again,rows.slice(0,18),'T01','后场技术')
    assert.equal(await again.locator('#savedCount').innerText(),'0')
    await storage(again,'reopen')
    await again.close()
    assert.equal(context.pages().length,0)
    assert.equal(report.downloads,3)
    report.cases.push('t07-offline-reopen')
    report.regressions = {bug113:{},bug114:{},bug115:{downloads:0,exports:[],notices:[]},bug116:{},bug117:{}}
    extra = await context.newPage()
    await regressions(extra,url,rows,report.regressions)
    assert.equal(extra.url(),url)
    await extra.close()
    assert.equal(context.pages().length,0)
    assert.equal(report.regressions.bug115.downloads,1)
    assert.equal(report.downloads,3)
    assert.deepEqual(issues,[])
  } finally {
    await context.close()
  }
  report.phase = 'scaled'
  const scaled = await browser.newContext({offline:true,serviceWorkers:'block',deviceScaleFactor:2,
    reducedMotion:'reduce',viewport:{width:640,height:400}})
  try {
    await scaled.route('**/*',route => {
      if (allowed(route.request())) return route.continue()
      flag('blocked resource')
      return route.abort()
    })
    const page = await scaled.newPage()
    page.setDefaultTimeout(5000)
    page.on('pageerror',()=>flag('script'))
    page.on('console',msg=>{ if (msg.type()==='error') flag('console error') })
    await page.goto(url)
    await current(page,rows[0])
    await page.locator('#picker').selectOption('T18')
    await focused(page,'#title')
    await layout(page,'640x400-2x')
    await shot(page,'640x400-2x',true)
  } finally {
    await scaled.close()
  }
  assert.deepEqual(issues,[])
}

async function main() {
  assert.equal(process.argv.length,3)
  const version = process.argv[2]
  assert.match(version,/^[a-f0-9]{12}$/u)
  const area = directory(directory(root,'.local',true),'115a',true)
  folder = fs.mkdtempSync(path.join(area,'tmp'))
  console.log(path.basename(folder))
  const temp = directory(folder,'tmp',true)
  for (const key of ['TEMP','TMP','TMPDIR']) process.env[key] = temp
  report.build = checkBuild(version)
  const rows = sourceRows()
  const url = pathToFileURL(path.join(root,'out','guide',version,filename)).href
  report.phase = 'launch'
  const runtime = path.join(require('node:os').homedir(),'.cache/codex-runtimes/codex-primary-runtime/dependencies/node')
  const modulePath = require.resolve('playwright/package.json',{paths:[root,runtime]})
  const {chromium} = require(path.dirname(modulePath))
  report.node = process.version
  report.playwright = require(modulePath).version
  const browser = await chromium.launch({channel:'chrome',headless:true,downloadsPath:directory(folder,'downloads',true),
    args:['--disable-background-networking','--disable-component-update','--disable-sync','--disable-extensions']})
  try {
    report.chrome = browser.version()
    report.phase = 'startup'
    await exercise(browser,url,rows)
  } finally {
    await browser.close()
  }
  report.phase = 'verify'
  assert.deepEqual(report.notices.filter(r=>r.hits.length),[])
  assert.deepEqual(checkBuild(version),report.build)
  for (const [name,info] of Object.entries(report.files)) {
    assert.equal(sha(fs.readFileSync(path.join(folder,name))),info.sha256)
  }
  report.phase = 'complete'
  report.passed = true
}

main().catch(error=>{
  report.failure = {name:error.name,code:error.code||null}
  if (folder) fs.writeFileSync(path.join(folder,'failure.log'),String(error.stack),{flag:'wx'})
  console.error('115A failure',report.phase,error.name)
  process.exitCode = 1
}).finally(()=>{
  if (!folder) return
  const data = JSON.stringify(report,null,2)+'\n'
  fs.writeFileSync(path.join(folder,'result.json'),data,{flag:'wx'})
  console.log(report.phase,sha(data))
})

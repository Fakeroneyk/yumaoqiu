'use strict'

// Disposable file: copies only. No server, clock emulation or direct calls into the board.
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const {fileURLToPath, pathToFileURL} = require('node:url')
const {chromium} = require('playwright')

const root = path.resolve(__dirname, '../..')
const board = '项目看板.html'
const assets = 'management/board'
const script = assets + '/data.js'
const files = [board, assets + '/style.css', assets + '/app.js', script]
const canonical = p => fs.realpathSync.native(p)
const original = name => {
  assert.ok(files.includes(name))
  const file = path.join(root, name)
  assert.equal(canonical(file), file)
  return fs.readFileSync(file)
}
const decode = raw => {
  const match = /^\s*RallyBoard\.load\(([\s\S]+)\);\s*$/.exec(raw.toString('utf8'))
  assert.ok(match, 'expected a single data call')
  return JSON.parse(match[1])
}
const encode = model => 'RallyBoard.load(' + JSON.stringify(model) + ');\n'
const later = model => {
  const copy = structuredClone(model)
  const stamp = copy.published
  const local = new Date(stamp.slice(0, 19) + 'Z')
  copy.published = new Date(+local + 1000).toISOString().slice(0, 19) + stamp.slice(19)
  return copy
}
const current = data => data.steps.find(step => step.id === data.focus)
const stageOf = id => id.split('.')[0]
const subset = (data, stage) => data.steps.filter(step => stage === 'all' || step.id.startsWith(stage + '.'))
const stepAt = (page, id) => page.locator('details[data-id="' + id + '"]')
const stageAt = (page, id) => page.locator('[data-stage="' + id + '"]')
const shown = page => page.locator('#board details[data-id]:visible').evaluateAll(rows => rows.map(x => x.dataset.id))
const viewport = (width, height) => ({width, height})

function directory(parent, name) {
  const dir = path.join(parent, name)
  fs.mkdirSync(dir, {recursive:true})
  assert.equal(canonical(dir), dir)
  return dir
}

function copy(run, name, data) {
  const dir = directory(run, name)
  directory(dir, assets)
  for (const file of files) {
    if (file === script && data === null) continue
    fs.writeFileSync(path.join(dir, file), file === script ? data : original(file), {flag:'wx'})
  }
  const file = path.join(dir, script)
  let revision = 0
  return {
    url:pathToFileURL(path.join(dir, board)).href,
    change(raw) {
      const temp = file + '.' + (++revision) + '.tmp'
      if (raw === null) return fs.renameSync(file, temp)
      fs.writeFileSync(temp, raw, {flag:'wx'})
      fs.renameSync(temp, file)
    }
  }
}

async function warning(page, expected) {
  await page.waitForFunction(want => {
    const el = document.querySelector('#warning')
    return el && Boolean(el.getClientRects().length && el.innerText.trim()) === want
  }, expected, {timeout:12000})
}

async function loaded(page, data) {
  await page.waitForFunction(stamp => document.querySelector('#published')?.getAttribute('datetime') === stamp,
    data.published, {timeout:12000})
  await warning(page, false)
  await checkOverview(page, data)
  assert.match(await page.locator('#published').innerText(), /\d{4}-\d\d-\d\d \d\d:\d\d:\d\d/)
}

async function checkOverview(page, data) {
  const signed = data.stages.every(s => s.state === '已通过' && s.signoff) &&
    data.steps.every(s => s.state === '已通过')
  const focus = data.focus === '无' ? (signed ? '全部阶段已通过' : '等待验收或安排') : current(data).title
  const next = data.next === '无' ? '暂无后续步骤' : data.steps.find(s => s.id === data.next).title
  assert.equal(await page.locator('#focusTitle').innerText(), focus)
  assert.equal(await page.locator('#nextTitle').innerText(), next)
  assert.equal(await page.locator('#current').isVisible(), data.focus !== '无')
  assert.equal(await page.locator('#bugCount').innerText(), String(data.bugs.open.length))
  assert.equal(await page.locator('#published').getAttribute('datetime'), data.published)
}

async function checkStage(page, data, id) {
  const expected = subset(data, id).map(s => s.id).sort()
  assert.ok(expected.length, 'empty stage ' + id)
  await page.waitForFunction(count => Array.from(document.querySelectorAll('#board details[data-id]'))
    .filter(x => x.getClientRects().length).length === count, expected.length)
  assert.deepEqual((await shown(page)).sort(), expected, 'visible steps in ' + id)
}

async function navigate(page, data) {
  const active = stageOf(data.focus)
  await checkStage(page, data, active)
  for (const selector of ['#focusTitle', '#nextTitle', '#published', '#bugCount', '[data-stage="' + active + '"]']) {
    assert.ok(await page.locator(selector).evaluate(el => {
      const r = el.getBoundingClientRect()
      return r.height > 0 && r.top >= 0 && r.bottom <= innerHeight
    }), 'missing above fold: ' + selector)
  }
  for (const id of ['D', 'M0', 'M1', 'M2', 'M3', 'M4', 'M5', 'M6', 'M7', 'M8', 'all']) {
    const button = stageAt(page, id)
    if (id === 'M0') await button.press('Enter')
    else await button.click()
    await checkStage(page, data, id)
  }
  const state = page.locator('#state')
  const search = page.locator('#search')
  const focus = current(data)
  await state.selectOption('进行中')
  await search.fill(focus.title)
  await stepAt(page, data.focus).waitFor({state:'visible'})
  const ids = await shown(page)
  assert.ok(ids.includes(data.focus))
  assert.ok(ids.every(id => data.steps.find(s => s.id === id).state === '进行中'))
  await search.fill('不存在的项目步骤_ZZ000')
  await page.waitForFunction(() => !Array.from(document.querySelectorAll('#board details[data-id]'))
    .some(el => el.getClientRects().length))
  await page.locator('#reset').click()
  assert.equal(await search.inputValue(), '')
  assert.equal(await state.inputValue(), '')
  await stageAt(page, active === 'M8' ? 'M0' : 'M8').click()
  await page.locator('#current').press('Enter')
  const row = stepAt(page, data.focus)
  await row.waitFor({state:'visible'})
  await page.waitForFunction(id => {
    const r = document.querySelector('details[data-id="' + id + '"] summary')?.getBoundingClientRect()
    return r && r.top >= 0 && r.bottom <= innerHeight
  }, data.focus)
  const summary = row.locator('summary')
  await summary.focus()
  const open = await row.evaluate(el => el.open)
  await summary.press('Enter')
  assert.equal(await row.evaluate(el => el.open), !open)
  if (open) await summary.press('Enter')
  assert.ok((await row.innerText()).includes(focus.note))
  const link = row.locator('a').first()
  await link.waitFor({state:'visible'})
  assert.equal(await link.evaluate(el => el.href), new URL(focus.url, page.url()).href)
  await summary.press('Tab')
  assert.ok(await link.evaluate(el => el === document.activeElement), 'keyboard access to evidence')
}

async function compact(page, data, run) {
  await page.setViewportSize(viewport(360, 790))
  await page.evaluate(() => window.scrollTo(0, 0))
  const size = await page.evaluate(() => parseFloat(getComputedStyle(document.documentElement).fontSize))
  const failures = []
  for (const scale of [1, 2]) {
    if (scale === 2) await page.evaluate(px => document.documentElement.style.setProperty(
      'font-size', px + 'px', 'important'), size*2)
    const overflow = await page.evaluate(() => {
      const bad = []
      if (document.documentElement.scrollWidth > innerWidth+1) {
        const outside = Array.from(document.querySelectorAll('body *')).map(el => ({
          name:el.id || el.className || el.localName, right:el.getBoundingClientRect().right
        })).filter(x => x.right > innerWidth+1).sort((a,b) => b.right-a.right)
        bad.push({width:document.documentElement.scrollWidth, outside:outside.slice(0, 8)})
      }
      const selectors = '#focusTitle,#nextTitle,#published,#bugCount,button,summary,details[open] a,details[open] p'
      for (const el of document.querySelectorAll(selectors)) {
        if (!el.getClientRects().length || !el.clientWidth) continue
        if (el.scrollWidth > el.clientWidth+2 || el.scrollHeight > el.clientHeight+2) {
          bad.push([el.id || el.tagName, el.innerText.slice(0, 48)])
        }
      }
      return bad
    })
    if (overflow.length) {
      console.error('layout', scale, JSON.stringify(overflow))
      failures.push({scale, overflow})
    }
    assert.ok(await stepAt(page, data.focus).isVisible())
    await page.screenshot({path:path.join(run, 'narrow-' + scale + '.png')})
  }
  await page.evaluate(() => document.documentElement.style.removeProperty('font-size'))
  return failures
}

async function refresh(page, data, fixture) {
  const changed = later(data)
  const focus = current(changed)
  const active = stageOf(data.focus)
  const literal = '<b data-board-probe>核对</b>'
  focus.title += ' 更新'
  focus.note = literal + ' ' + focus.note
  const other = subset(changed, active).find(s => ![changed.focus, changed.next].includes(s.id)
    && ['待开展', '待验收'].includes(s.state)) || changed.steps.find(s => s.id === changed.next)
  assert.ok(other && ['待开展', '待验收'].includes(other.state), 'need an inactive step')
  other.state = other.state === '待开展' ? '待验收' : '待开展'
  changed.bugs.total++
  changed.bugs.open.push(Math.max(...changed.bugs.open, changed.bugs.total-1)+1)
  const bugs = Number(await page.locator('#bugCount').innerText())
  await page.setViewportSize(viewport(1200, 570))
  await stageAt(page, active).click()
  await page.locator('#state').selectOption('进行中')
  const query = current(data).title
  const search = page.locator('#search')
  await search.fill(query)
  const row = stepAt(page, data.focus)
  await row.waitFor({state:'visible'})
  if (!await row.evaluate(el => el.open)) await row.locator('summary').click()
  await search.focus()
  const scroll = await search.evaluate(el => {
    el.setSelectionRange(0, 1)
    window.scrollTo({top:Math.min(120, document.documentElement.scrollHeight-innerHeight), behavior:'instant'})
    return scrollY
  })
  assert.ok(scroll > 0, 'no meaningful scroll position to preserve')
  fixture.change(encode(changed))
  await loaded(page, changed)
  assert.equal(Number(await page.locator('#bugCount').innerText()), bugs+1)
  assert.equal(await search.inputValue(), query)
  assert.equal(await page.locator('#state').inputValue(), '进行中')
  assert.ok(await search.evaluate(el => document.activeElement === el &&
    el.selectionStart === 0 && el.selectionEnd === 1), 'lost search focus or selection')
  assert.ok(Math.abs((await page.evaluate(() => scrollY))-scroll) <= 2, 'scroll position changed')
  assert.ok(await row.evaluate(el => el.open))
  assert.ok((await row.innerText()).includes(literal))
  assert.equal(await page.locator('[data-board-probe]').count(), 0)
  await page.locator('#reset').click()
  await stageAt(page, stageOf(other.id)).click()
  await page.locator('#state').selectOption(other.state)
  assert.ok((await shown(page)).includes(other.id), 'state did not refresh')
  await page.locator('#reset').click()
  return changed
}

async function recover(page, data, fixture, bad) {
  const overview = () => page.evaluate(() => ['focusTitle', 'published', 'bugCount'].map(
    id => document.getElementById(id).innerText))
  const before = await overview()
  fixture.change(bad)
  await warning(page, true)
  assert.equal(await page.locator('#published').getAttribute('datetime'), data.published)
  assert.deepEqual(await overview(), before, 'failed update partially changed the overview')
  assert.ok((await shown(page)).length, 'last available board disappeared')
  const fresh = later(data)
  fixture.change(encode(fresh))
  await loaded(page, fresh)
  return fresh
}

async function rejectInitial(context, run, name, bad, data) {
  const fixture = copy(run, name, bad === null ? null : encode(bad))
  const page = await context.newPage()
  try {
    await page.goto(fixture.url)
    await warning(page, true)
    assert.equal((await shown(page)).length, 0)
    assert.equal(await page.locator('#gate a').count(), 0, name + ' exposed an invalid signoff')
    assert.equal(await page.locator('a[href^="https:"]').count(), 0)
    fixture.change(encode(data))
    await loaded(page, data)
    await checkStage(page, data, stageOf(data.focus))
    assert.equal(await page.locator('#gate a').count(), 0, 'unsigned active stage')
  } finally {
    await page.close()
  }
}

// Reuse the shapes of signed stages and reviews only in the isolated browser copy.
function closingModel(data, state, signed = false) {
  const model = structuredClone(data)
  const review = model.steps.find(s => s.state === '已通过')
  const proof = model.stages.find(s => s.state === '已通过').signoff
  for (const stage of model.stages) {
    stage.state = '已通过'
    stage.signoff ||= proof
  }
  for (const item of model.steps) {
    if (item.state !== '已通过') Object.assign(item, {state:'已通过', ref:review.ref, url:review.url})
  }
  const stage = model.stages.find(s => s.id === 'M8')
  const last = subset(model, stage.id).at(-1)
  if (!signed) {
    stage.state = state === '进行中' ? '进行中' : '未验收'
    stage.signoff = null
  }
  last.title = '合成收尾步骤'
  last.state = state
  model.focus = state === '进行中' ? last.id : '无'
  model.next = ['待开展', '待验收'].includes(state) ? last.id : '无'
  model.bugs = {total:model.bugs.total, closed:model.bugs.total, open:[]}
  return model
}

async function closing(page, data, fixture) {
  let good = data
  let stamp = data.published
  async function publish(draft, mode = 'refresh') {
    const candidate = later({...draft, published:stamp})
    stamp = candidate.published
    fixture.change(encode(candidate))
    if (mode !== 'timer') await page.locator('#refresh').click()
    if (mode === 'reject') {
      await warning(page, true)
      await checkOverview(page, good)
    } else {
      await loaded(page, candidate)
      good = candidate
    }
  }

  // Once the source ledger itself has closed, reconstruct two outstanding steps.
  let normal = data
  if (data.focus === '无' || data.next === '无') {
    normal = closingModel(data, '已通过', true)
    const [running, next] = subset(normal, 'M1')
    Object.assign(normal.stages.find(s => s.id === 'M1'), {state:'进行中', signoff:null})
    running.state = '进行中'
    next.state = '待开展'
    normal.focus = running.id
    normal.next = next.id
    await publish(normal)
  }
  await publish({...normal, next:'无'}, 'reject')
  await publish(normal)
  const skipped = structuredClone(normal)
  skipped.stages.find(s => s.id === stageOf(skipped.focus)).state = '未验收'
  skipped.focus = '无'
  await publish(skipped, 'reject')

  const last = closingModel(data, '进行中')
  await publish(last)
  await stageAt(page, 'M0').click()
  await page.locator('#current').click()
  await checkStage(page, last, 'M8')
  assert.ok(await stepAt(page, last.focus).evaluate(el => el.open))
  const pending = closingModel(data, '待验收')
  await publish(pending, 'timer')
  assert.equal(await page.locator('#verifyCount').innerText(), '1')
  await publish({...pending, next:'无'}, 'reject')
  await publish(closingModel(data, '待开展'))
  await publish(closingModel(data, '受阻'))
  assert.equal(await page.locator('#blockedCount').innerText(), '1')
  const unsigned = closingModel(data, '已通过')
  await publish(unsigned)
  const gate = page.locator('#gate a')
  assert.equal(await gate.count(), 0)
  const complete = closingModel(data, '已通过', true)
  const wrong = structuredClone(complete)
  wrong.stages.find(s => s.id === 'M8').signoff = null
  await publish(wrong, 'reject')
  assert.equal(await gate.count(), 0)
  await publish(complete)
  assert.equal(await gate.getAttribute('href'), complete.stages.find(s => s.id === 'M8').signoff)
  assert.equal(await page.locator('#verifyCount').innerText(), '0')
  assert.equal(await page.locator('#bugList').textContent(), '暂无开放项')
  const badStep = structuredClone(complete)
  subset(badStep, 'M8').at(-1).url = 'management/ACCEPTANCE.md'
  await publish(badStep, 'reject')
  await publish(unsigned)
  assert.equal(await gate.count(), 0)
  await publish(data)
}

async function launch() {
  const args = ['--disable-background-networking', '--disable-component-update', '--disable-sync',
    '--host-resolver-rules=MAP * ~NOTFOUND']
  try {
    return await chromium.launch({channel:'msedge', headless:true, args})
  } catch (error) {
    if (!/not found|doesn't exist|not installed/i.test(error.message)) throw error
    return chromium.launch({channel:'chrome', headless:true, args})
  }
}

async function main() {
  const options = process.argv.slice(2)
  assert.ok(!options.length || (options.length === 1 && options[0] === '--closing'))
  const raw = original(script)
  const data = decode(raw)
  const closingOnly = options.includes('--closing') || data.focus === '无' || data.next === '无'
  const lab = directory(directory(root, '.local'), 'board-window')
  const run = fs.mkdtempSync(path.join(lab, 'tmp-'))
  console.log(path.basename(run))
  const real = copy(run, closingOnly ? 'closing' : 'normal', raw)
  const browser = await launch()
  const external = [], errors = []
  let syntaxFault = false
  let expectedErrors = 0
  try {
    const context = await browser.newContext({offline:true, serviceWorkers:'block',
      viewport:viewport(1440, 960), reducedMotion:'reduce'})
    context.setDefaultTimeout(6000)
    const allowed = url => {
      if (!url.startsWith('file:')) return false
      const relative = path.relative(run, fileURLToPath(url))
      return !relative.startsWith('..') && files.includes(relative.split(path.sep).slice(1).join('/'))
    }
    context.on('request', req => { if (!allowed(req.url())) external.push(req.resourceType()) })
    await context.route('**/*', route => allowed(route.request().url()) ? route.continue() : route.abort())
    await context.routeWebSocket('**/*', socket => { external.push('websocket'); return socket.close() })
    context.on('page', page => page.on('pageerror', error => {
      // Edge exposes an incomplete local script as Error, not always SyntaxError.
      if (syntaxFault && error.message === 'Unexpected end of input' && expectedErrors === 0) {
        expectedErrors++
      } else errors.push(error.message)
    }))
    const page = await context.newPage()
    let navigations = 0
    page.on('framenavigated', frame => { if (frame === page.mainFrame()) navigations++ })
    await page.goto(real.url)
    await loaded(page, data)
    if (closingOnly) {
      await closing(page, data, real)
      assert.equal(navigations, 1, 'unexpected main document reload')
      await context.close()
      console.log('OK closing, polling, review rollback and source state recovery')
      return
    }
    await page.screenshot({path:path.join(run, 'wide.png')})
    await navigate(page, data)
    const layout = await compact(page, data, run)
    console.log('navigation, keyboard OK, layout errors', layout.length)
    let model = await refresh(page, data, real)
    console.log('live data, state, focus, selection and scroll OK')
    model = await recover(page, model, real, null)
    syntaxFault = true
    model = await recover(page, model, real, 'RallyBoard.load({')
    syntaxFault = false
    const escaped = later(model)
    current(escaped).url = '../outside.md'
    model = await recover(page, model, real, encode(escaped))
    const wrongTime = later(model)
    wrongTime.published = 2026
    current(wrongTime).title = '错误时间不应替换此标题'
    wrongTime.bugs.open.push(++wrongTime.bugs.total)
    model = await recover(page, model, real, encode(wrongTime))
    assert.equal(navigations, 1, 'unexpected main document reload')
    await page.close()
    console.log('missing, malformed, escaping and numeric-date updates rejected and recovered OK')
    const unsafe = later(data)
    current(unsafe).url = 'https://example.invalid/evidence.md'
    const forged = url => {
      const bad = later(data)
      const stage = bad.stages.find(s => s.id === stageOf(data.focus))
      assert.equal(stage.signoff, null)
      stage.signoff = url
      return bad
    }
    const signed = data.stages.find(s => s.id === 'M0').signoff
    assert.ok(signed && signed.includes('/REVIEW-'))
    await Promise.all([
      rejectInitial(context, run, 'initial', null, data),
      rejectInitial(context, run, 'invalid', unsafe, data),
      rejectInitial(context, run, 'escape-signoff', forged('../outside.md'), data),
      rejectInitial(context, run, 'wrong-signoff', forged(signed), data)
    ])
    await context.close()
    assert.deepEqual(layout, [], 'layout overflow')
  } finally {
    await browser.close()
    assert.deepEqual(external, [], 'unexpected network or local request')
    assert.deepEqual(errors, [], 'unexpected browser error')
  }
  console.log('OK initial recovery, no external requests or unexpected errors, injected syntax errors', expectedErrors)
}

main().catch(error => { console.error(error); process.exitCode = 1 })

'use strict'

const RallyBoard = (() => {
  const $ = id => document.getElementById(id)
  const statuses = ['已通过', '进行中', '待验收', '受阻', '待开展']
  const stageIds = ['D', 'M0', 'M1', 'M2', 'M3', 'M4', 'M5', 'M6', 'M7', 'M8']
  const stageOf = id => id.split('.')[0]
  const node = (tag, text = '', cls = '') => {
    const el = document.createElement(tag)
    el.className = cls
    el.textContent = text
    return el
  }
  const link = (text, url) => {
    const a = node('a', text)
    a.href = url
    a.target = '_blank'
    a.rel = 'noopener'
    return a
  }
  const validUrl = url => typeof url === 'string' &&
    /^(?:management\/(?:BACKLOG|ACCEPTANCE)\.md|docs\/(?:01-项目规划\/项目委托原文\.txt|(?:06-测试与验收|08-评审记录)\/[\p{L}\d_-]+\.md))$/u.test(url)
  const classify = state => 's' + statuses.indexOf(state)
  const count = (items, state) => items.filter(item => item.state === state).length
  const text = v => typeof v === 'string' && v.trim().length > 0
  const review = v => validUrl(v) && v.startsWith('docs/08-评审记录/REVIEW-')

  function timestamp(value) {
    if (typeof value !== 'string' ||
        !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?[+-]\d\d:\d\d$/.test(value) ||
        !Number.isFinite(Date.parse(value))) return false
    const local = value.slice(0, 19)
    return new Date(local + 'Z').toISOString().slice(0, 19) === local
  }

  function validate(d) {
    const {total, closed, open} = d.bugs
    if (d.version !== 1 || !timestamp(d.published) ||
        !Number.isSafeInteger(total) || !Number.isSafeInteger(closed) || closed < 0 ||
        !Array.isArray(open) || total !== closed + open.length || new Set(open).size !== open.length ||
        open.some(n => !Number.isSafeInteger(n) || n < 1 || n > total)) return false
    if (d.stages.length !== stageIds.length || !Array.isArray(d.steps)) return false
    const ids = new Map()
    for (const row of d.steps) {
      if (typeof row.id !== 'string' || !/^(?:D|M[0-8])\.\d{2,3}$/.test(row.id) || ids.has(row.id) ||
          !statuses.includes(row.state) || ![row.group, row.title, row.note, row.ref].every(text) ||
          !validUrl(row.url) || (row.state === '已通过' && !review(row.url))) return false
      ids.set(row.id, row.state)
    }
    const running = count(d.steps, '进行中')
    const upcoming = count(d.steps, '待开展') + count(d.steps, '待验收')
    if (running ? ids.get(d.focus) !== '进行中' : d.focus !== '无') return false
    if (upcoming ? !['待开展', '待验收'].includes(ids.get(d.next)) : d.next !== '无') return false
    return d.stages.every((stage, i) => {
      const items = d.steps.filter(x => stageOf(x.id) === stage.id)
      return stage.id === stageIds[i] && text(stage.name) && text(stage.gate) && items.length > 1 &&
        (stage.state === '已通过' ? review(stage.signoff) && count(items, '已通过') === items.length :
          stage.signoff === null && stage.state === (stageOf(d.focus) === stage.id ? '进行中' : '未验收'))
    })
  }

  let data, selected
  const stageButtons = new Map()
  const rows = new Map()
  const first = () => data.steps.find(x => x.id === data.focus)
  const choose = (id, state = '') => {
    selected = id
    $('state').value = state
    $('search').value = ''
    showStage()
  }

  function drawOverview() {
    const current = first()
    const next = data.steps.find(x => x.id === data.next)
    const passed = count(data.stages.filter(s => s.id !== 'D'), '已通过')
    $('gateCount').textContent = '工程 ' + passed + ' / 9'
    const finished = data.stages.every(s => s.state === '已通过')
    $('activeLabel').textContent = current ? current.id + '  进行中' : '项目状态'
    $('focusGroup').textContent = current?.group || ''
    $('focusTitle').textContent = current?.title || (finished ? '全部阶段已通过' : '等待验收或安排')
    $('focusNote').textContent = current?.note || (finished ?
      '设计与工程 M0–M8 均已签署，可按阶段查看验收依据。' : '暂无进行中的步骤，尚有未获签署的阶段。')
    $('current').hidden = !current
    $('nextTitle').textContent = next?.title || '暂无后续步骤'
    const total = node('small', ' / ' + data.steps.length)
    $('doneCount').replaceChildren(String(count(data.steps, '已通过')), total)
    $('verifyCount').textContent = count(data.steps, '待验收')
    $('blockedCount').textContent = count(data.steps, '受阻')
    const {total: bugs, closed, open} = data.bugs
    $('bugCount').textContent = open.length
    $('bugText').textContent = '累计 ' + bugs + ' 项，限定范围内关闭 ' + closed + ' 项'
    $('bugList').textContent = open.map(n => 'BUG-' + String(n).padStart(3, '0')).join('  ·  ') || '暂无开放项'
    $('published').dateTime = data.published
    $('published').textContent = data.published.slice(0, 19).replace('T', ' ')
    for (const stage of [...data.stages, {id: 'all', name: '全部步骤'}]) {
      const id = stage.id
      let btn = stageButtons.get(id)
      if (!btn) {
        btn = node('button')
        btn.dataset.stage = id
        btn.onclick = () => {
          choose(id)
          if (window.innerWidth < 861) $('stageTitle').scrollIntoView({block:'start'})
        }
        stageButtons.set(id, btn)
        $('nav').append(btn)
      }
      const items = id === 'all' ? data.steps : data.steps.filter(x => stageOf(x.id) === id)
      const info = node('span', stage.name, 'name')
      const tally = count(items, '已通过') + ' / ' + items.length
      info.append(node('small', (stage.state || '跨阶段') + ' · ' + tally + ' 步通过'))
      btn.className = classify(stage.state)
      btn.replaceChildren(node('span', id === 'all' ? '≡' : id === 'D' ? '设计' : id, 'index'), info)
    }
  }

  function showStage() {
    for (const [id, button] of stageButtons) button.setAttribute('aria-pressed', id === selected)
    const stage = data.stages.find(x => x.id === selected)
    const items = stage ? data.steps.filter(x => stageOf(x.id) === selected) : data.steps
    $('stageTitle').textContent = stage ? (selected === 'D' ? '' : selected + '  ') + stage.name : '全部步骤'
    $('stageBadge').textContent = stage ? stage.state : ''
    $('stageBadge').className = stage ? 'pill ' + classify(stage.state) : ''
    $('stageDone').textContent = '已通过 ' + count(items, '已通过') + ' / ' + items.length + ' 步'
    $('gate').textContent = stage ? '验收条件 · ' + stage.gate : '按交付阶段展示，包含设计基线及工程 M0–M8。'
    if (stage?.state === '已通过' && review(stage.signoff)) $('gate').append(' ', link('阶段签署 ↗', stage.signoff))
    $('states').replaceChildren()
    $('segments').replaceChildren()
    for (const status of statuses) {
      const n = count(items, status)
      if (!n) continue
      const bar = node('div', '', classify(status))
      bar.style.flexGrow = n
      $('segments').append(bar)
      const filter = node('button', status + ' ' + n, classify(status))
      filter.onclick = () => {
        $('state').value = $('state').value === status ? '' : status
        filterRows()
      }
      filter.dataset.status = status
      $('states').append(filter)
    }
    const groups = new Map()
    const focus = first()
    // Show the active work package first without hiding earlier results.
    const key = item => (stage ? '' : stageOf(item.id) + '  ·  ') + item.group
    if (stage && focus && stageOf(focus.id) === stage.id) groups.set(key(focus), [])
    for (const item of items) {
      if (!groups.has(key(item))) groups.set(key(item), [])
      groups.get(key(item)).push(item)
    }
    const fragment = document.createDocumentFragment()
    for (const [name, group] of groups) {
      const section = node('section', '', 'group')
      section.append(node('h3', name))
      for (const item of group) {
        const detail = rows.get(item.id) || node('details')
        rows.set(item.id, detail)
        detail.dataset.id = item.id
        detail.className = item === focus ? 'focus' : ''
        const summary = node('summary')
        summary.append(node('span', item.id, 'stepId'), node('span', item.title, 'title'),
          node('span', item.state, 'pill ' + classify(item.state)))
        const description = node('div', '', 'description')
        description.append(node('p', item.note), link(item.ref + ' ↗', item.url))
        detail.replaceChildren(summary, description)
        section.append(detail)
      }
      fragment.append(section)
    }
    $('list').replaceChildren(fragment)
    filterRows()
  }

  function filterRows() {
    const term = $('search').value.toLowerCase().trim()
    const state = $('state').value
    let found = 0
    for (const tag of $('states').children) tag.setAttribute('aria-pressed', tag.dataset.status === state)
    for (const item of data.steps) {
      if (selected !== 'all' && stageOf(item.id) !== selected) continue
      const match = (!state || state === item.state) &&
        [item.id, item.title, item.group, item.note, item.ref].some(s => s.toLowerCase().includes(term))
      rows.get(item.id).hidden = !match
      if (match) found++
    }
    for (const section of $('list').children) section.hidden = !section.querySelector('details:not([hidden])')
    $('empty').hidden = found > 0
    $('result').textContent = (term || state) && found ? '找到 ' + found + ' 个步骤' : ''
  }

  function update(model) {
    const active = document.activeElement
    const signedLink = $('gate').contains(active)
    const id = active.closest('details')?.dataset.id
    const scroll = window.scrollY
    const initial = !data
    data = model
    if (initial) {
      const target = first() || data.steps.find(item => item.id === data.next)
      selected = target ? stageOf(target.id) : data.stages.find(s => s.state !== '已通过')?.id || 'M8'
    }
    drawOverview()
    showStage()
    $('board').hidden = false
    if (initial) return
    if (signedLink || id) {
      const target = signedLink ? $('gate').querySelector('a') : rows.get(id)?.querySelector(active.localName)
      const fallback = stageButtons.get(selected)
      const button = target?.getClientRects().length ? target : fallback
      button.focus({preventScroll:true})
    }
    if (active.dataset.status) {
      const tag = [...$('states').children].find(b => b.dataset.status === active.dataset.status) || $('state')
      tag.focus({preventScroll:true})
    }
    window.scrollTo(0, scroll)
  }

  for (const status of statuses) $('state').append(new Option(status, status))
  $('search').oninput = filterRows
  $('state').onchange = filterRows
  $('reset').onclick = () => choose(selected)
  $('current').onclick = () => {
    if (!first()) return
    choose(stageOf(data.focus))
    const row = rows.get(data.focus)
    row.open = true
    row.querySelector('summary').focus({preventScroll:true})
    row.scrollIntoView({block:'center'})
  }
  $('bugs').onclick = () => {
    $('bugPanel').hidden = !$('bugPanel').hidden
    $('bugs').setAttribute('aria-expanded', !$('bugPanel').hidden)
  }
  for (const btn of document.querySelectorAll('[data-metric]')) {
    btn.onclick = () => {
      choose('all', btn.dataset.metric)
      $('stageTitle').scrollIntoView({block:'start'})
    }
  }

  // A new local classic script works on file: without fetch, a server or a background process.
  let pending, candidate
  function readBoard() {
    if (pending) return
    const script = document.createElement('script')
    script.src = 'management/board/data.js?t=' + Date.now()
    candidate = null
    pending = script
    const timer = setTimeout(() => finish(false), 4500)
    function finish(success) {
      if (pending !== script) return
      clearTimeout(timer)
      pending = null
      script.remove()
      let ok = false
      try {
        ok = success && candidate && validate(candidate)
        if (ok && (!data || data.published !== candidate.published)) update(candidate)
      } catch {
        ok = false
      }
      $('warning').hidden = Boolean(ok)
      $('warning').textContent = ok ? '' : '台账读取失败。' +
        (data ? '仍显示上次成功读取的版本。' : '请保留项目目录结构。') + ' 页面会自动重试。'
      $('light').className = ok ? 'ok' : 'failed'
      $('syncState').textContent = ok ?
        '本地同步 · ' + new Date().toTimeString().slice(0, 8) + ' 已读取' : '等待重新读取'
    }
    script.onload = () => finish(true)
    script.onerror = () => finish(false)
    document.head.append(script)
  }

  $('refresh').onclick = readBoard
  window.setInterval(() => { if (!document.hidden) readBoard() }, 5000)
  document.addEventListener('visibilitychange', () => { if (!document.hidden) readBoard() })
  readBoard()
  return {load(model) { if (pending && document.currentScript === pending) candidate = model }}
})()

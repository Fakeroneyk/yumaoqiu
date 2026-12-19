'use strict'
;(() => {
  const ledger = globalThis.RallyBook
  const $ = id => document.getElementById(id)
  const main = document.querySelector('main')
  const settings = $('settings')
  const dialog = $('confirm')
  const choices = {A:'甲得分', B:'乙得分', pending:'待核', let:'重发', replay:'跳过重播', training:'训练'}
  const modes = {unknown:'对阵未定', singles:'单打', doubles:'双打'}
  const quick = [...$('quick').querySelectorAll('button')]
  const fields = ['from', 'to', 'note']
  let book = null
  let view = null
  let editing = null
  let busy = false
  let setupTouched = false

  function show(id, value) {
    $(id).textContent = value
  }

  function focus(id) {
    $(id).focus({preventScroll:true})
    $(id).scrollIntoView({block:'nearest'})
  }

  function status(message, problem = false) {
    $('status').classList.toggle('problem', problem)
    show('status', message)
    if (message) focus('status')
  }

  function draft() {
    return editing !== null || fields.some(name => $(name).value !== '')
  }

  function requireReady() {
    if (!draft()) return true
    show('feedback', '请先点选结果记入当前回合，或取消编辑、清空未记入的内容。')
    focus('feedback')
    return false
  }

  function readableChanges() {
    const content = $('impactText')
    const scroll = content.scrollHeight > content.clientHeight
    content.tabIndex = scroll ? 0 : -1
    $('scrollHint').hidden = !scroll
  }
  window.addEventListener('resize', () => { if (dialog.open) readableChanges() })

  function ask(title, details, label, score = '') {
    show('question', title)
    $('scoreImpact').hidden = !score
    show('scoreImpact', score)
    show('impactText', details)
    show('yes', label)
    return new Promise(resolve => {
      dialog.returnValue = ''
      dialog.addEventListener('close', () => resolve(dialog.returnValue === 'yes'), {once:true})
      dialog.showModal()
      $('impactText').scrollTop = 0
      readableChanges()
    })
  }

  $('no').onclick = () => dialog.close('no')
  $('yes').onclick = () => dialog.close('yes')

  async function exclusive(task) {
    if (busy) return
    const origin = document.activeElement
    busy = true
    main.inert = true
    try {
      await task()
    } finally {
      busy = false
      main.inert = false
      if (origin instanceof HTMLElement && origin.isConnected) origin.focus({preventScroll:true})
    }
  }

  function description(c) {
    return [c.game ? '第 ' + c.game + ' 局' : '局次未定', modes[c.mode],
      c.target ? c.target + ' 分制' : '规则未定'].join('  ·  ')
  }

  function scoreText(v) {
    return v.score ? '暂记 ' + v.score.join('∶') : '本稿新增 ' + v.points.join('∶')
  }

  function setupNote() {
    const form = settings.elements
    const target = form.rule.value
    $('initial').hidden = form.opening.value !== 'known'
    const rule = !target ? '规则未定，不判断局末。' :
      (target === '21' ? '20 平后净胜 2 分，30 分封顶。' : '14 平后净胜 2 分，21 分封顶。')
    show('ruleNote', rule + (form.opening.value === 'unknown' ? '起分未知时仅统计本稿得分。' :
      '只记甲乙两方得分，换边后不交换身份。'))
  }

  function configValue() {
    const form = settings.elements
    const opening = form.opening.value
    const integer = id => {
      const value = $(id).value
      if (!/^(0|[1-9]\d?)$/.test(value)) throw new Error('请填写双方起分，用 0 至 30 的整数。')
      return Number(value)
    }
    return {
      title:$('title').value.trim(), game:Number($('number').value) || null, mode:$('mode').value,
      target:Number(form.rule.value) || null,
      initial:opening === 'known' ? [integer('a'), integer('b')] : opening === 'zero' ? [0,0] : null
    }
  }

  function setupPage() {
    if (busy || !requireReady()) return
    const c = view.config
    $('title').value = c.title
    $('number').value = c.game ?? ''
    $('mode').value = c.mode
    settings.elements.rule.value = c.target ?? ''
    settings.elements.opening.value = !c.initial ? 'unknown' : c.initial.some(Boolean) ? 'known' : 'zero'
    $('a').value = c.initial?.[0] ?? ''
    $('b').value = c.initial?.[1] ?? ''
    show('setupTitle','修改局设置')
    $('start').querySelector('span').textContent = '核对变化'
    $('open').hidden = true
    $('cancelSettings').hidden = false
    $('workspace').hidden = true
    $('setup').hidden = false
    show('configError', '')
    setupNote()
    focus('setupTitle')
  }

  function workspace() {
    $('setup').hidden = true
    $('workspace').hidden = false
    show('configError','')
  }

  function when(row) {
    return row.start === null ? '未记时刻' : ledger.clock(row.start) + ' – ' + ledger.clock(row.end)
  }

  function summary(v) {
    const notes = []
    if (v.config.initial?.some(Boolean)) notes.push('局中起记')
    if (v.change !== null) notes.push('#' + v.change + ' 后换边，甲乙不变')
    if (v.pending) notes.push(v.pending + ' 条待核未计分')
    if (v.terminal !== null) notes.push('#' + v.terminal + ' 达到预设局末')
    else if (v.score && v.config.target) notes.push('尚未达到预设局末')
    else notes.push('起分或规则未定，无法判断局末')
    if (v.after) notes.push('局末后还有 ' + v.after + ' 条得分或重发，请核对')
    return notes.join('。') + '。'
  }

  function node(tag, text, className) {
    const el = document.createElement(tag)
    if (text !== undefined) el.textContent = text
    if (className) el.className = className
    return el
  }

  function rowButton(parent, text, id, type, blocked, hint) {
    const btn = node('button', text)
    btn.type = 'button'
    btn.title = hint
    btn.setAttribute('aria-label', hint + '回合 #' + id)
    btn.dataset.id = id
    btn.dataset.type = type
    btn.disabled = blocked
    parent.append(btn)
  }

  function renderRows(target) {
    const list = $('rows')
    const previous = list.scrollTop
    const locked = view.rev >= 1024
    const rows = view.rows.map((row, index) => {
      const li = node('li')
      li.id = 'row' + row.id
      if (row.id === editing) li.className = 'active'
      const info = node('div')
      const point = row.score === null ? '' : '　' + row.score.join('∶')
      info.append(node('strong', (index + 1) + '. ' + choices[row.choice] + point))
      info.append(node('small', '回合 #' + row.id + '　' + when(row)))
      const actions = node('div', undefined, 'actions')
      rowButton(actions, '上移', row.id, 'up', locked || !index, '上移')
      rowButton(actions, '下移', row.id, 'down', locked || index === view.rows.length - 1, '下移')
      rowButton(actions, '编辑', row.id, 'edit', locked, '编辑')
      li.append(info, actions)
      if (row.note) li.append(node('p', row.note, 'memo'))
      return li
    })
    list.replaceChildren(...rows)
    $('empty').hidden = Boolean(rows.length)
    const active = target && $('row' + target)
    if (active) list.scrollTop = active.offsetTop - list.offsetTop - list.clientHeight / 2
    else list.scrollTop = previous
  }

  function entryControls() {
    const locked = view.rev >= 1024
    const row = view.rows.find(r => r.id === editing)
    $('cancelEdit').hidden = !row
    $('discard').hidden = Boolean(row) || !draft()
    show('entryHeading', row ? '编辑回合 #' + editing : '记录回合')
    for (const button of quick) {
      button.disabled = locked || (!row && view.rows.length >= 256)
      button.classList.toggle('chosen', Boolean(row && row.choice === button.dataset.choice))
    }
    fields.forEach(name => { $(name).disabled = locked || (!row && view.rows.length >= 256) })
    let hint = '点选结果立即记入。重发由原发球员重发。待核、重播和训练均不加分。'
    if (locked) hint = '已达 1024 步上限。只可查阅和下载，请保留工作稿。'
    else if (row) hint = '当前为' + choices[row.choice] + '。修改后选择结果，确认前可核对比分。'
    else if (view.rows.length >= 256) hint = '已达 256 个回合，可编辑已有记录或下载工作稿。'
    show('entryHint', hint)
  }

  function clearEntry() {
    editing = null
    fields.forEach(id => { $(id).value = '' })
    show('feedback','')
    $('detail').open = false
  }

  function display(next, target) {
    const updated = ledger.project(next)
    book = next
    view = updated
    clearEntry()
    workspace()
    const c = view.config
    show('heading', c.title)
    show('gameInfo', description(c))
    show('revision', '修订 ' + view.rev + ' / 1024')
    show('scoreLabel', view.score ? '暂记比分' : '本稿新增得分')
    show('origin', c.initial ? '起分 ' + c.initial.join('∶') : '起分未知')
    const scores = view.score || view.points
    show('scoreA', scores[0])
    show('scoreB', scores[1])
    show('scoreNote', summary(view))
    show('counts', view.rows.length + ' 个回合　' + view.pending + ' 条待核　' + view.untimed + ' 条缺时刻')
    $('undo').disabled = !view.canUndo || view.rev >= 1024
    $('redo').disabled = !view.canRedo || view.rev >= 1024
    $('configure').disabled = view.rev >= 1024
    entryControls()
    renderRows(target)
  }

  function parseTime(raw) {
    if (!raw) return null
    const match = /^(?:(\d{1,2}):)?(\d{1,2}):([0-5]\d)(?:\.(\d{1,3}))?$/.exec(raw)
    if (!match || Number(match[2]) >= 60) throw new Error('请用分:秒或时:分:秒，秒后可加 1 至 3 位小数。')
    return ((Number(match[1] || 0) * 60 + Number(match[2])) * 60 + Number(match[3])) * 1000 +
      Number((match[4] || '').padEnd(3, '0'))
  }

  function firstDifference(v, next) {
    const i = v.rows.findIndex((row,i) => JSON.stringify(row) !== JSON.stringify(next.rows[i]))
    const index = i < 0 ? v.rows.length : i
    const desc = row => row ? '#' + row.id + ' ' + choices[row.choice] + ' · ' + when(row) +
      (row.note ? '\n' + row.note : '') : '无'
    return '第 ' + (index + 1) + ' 条起重新核算\n' + desc(v.rows[index]) + '\n→ ' + desc(next.rows[index])
  }

  function configSummary(c) {
    return c.title + ' · ' + description(c) + ' · 起分' + (c.initial ? c.initial.join('∶') : '未知')
  }

  async function change(action, label) {
    if (busy) return
    show('feedback','')
    show('configError','')
    const before = book
    const candidate = ledger.apply(book, view.rev, action)
    const next = ledger.project(candidate)
    if (action.type !== 'add') {
      const details = JSON.stringify(next.config) !== JSON.stringify(view.config)
        ? configSummary(view.config) + '\n→ ' + configSummary(next.config)
        : firstDifference(view, next)
      const impact = details + '\n\n' + summary(next)
      const score = scoreText(view) + ' → ' + scoreText(next)
      let ok = false
      await exclusive(async () => { ok = await ask(label + '？', impact, '确认' + label, score) })
      if (!ok || book !== before) return
    }
    display(candidate, action.type === 'add' ? next.rev : action.id)
    status(action.type === 'add' ? '' : '已' + label + '，' + scoreText(view) + '。')
  }

  // Single-line inputs can silently join rows or truncate text before validation.
  // Let the existing validators see the entire field and reject multiline transfers.
  for (const name of ['a','b','title',...fields]) {
    const target = $(name)
    for (const type of ['paste','drop','beforeinput']) {
      target.addEventListener(type, event => {
        const transfer = event.clipboardData ?? event.dataTransfer
        const content = transfer ? transfer.getData('text/plain') : event.data
        if (content && /[\r\n\u2028\u2029]/u.test(content)) {
          event.preventDefault()
          show(fields.includes(name) ? 'feedback' : 'configError', '请只输入单行内容。原值已保留。')
        }
      })
    }
  }

  settings.oninput = () => {
    setupTouched = true
    show('configError', '')
    setupNote()
  }
  settings.onsubmit = async event => {
    event.preventDefault()
    if (busy) return
    try {
      const config = configValue()
      if (book) await change({type:'config', config}, '修改设置')
      else {
        display(ledger.create(config))
        status('')
        focus('heading')
      }
    } catch (error) {
      show('configError', error.message)
    }
  }
  $('cancelSettings').onclick = () => {
    if (!busy) { workspace(); focus('configure') }
  }
  $('configure').onclick = setupPage

  async function guarded(fn) {
    if (busy) return
    try {
      await fn()
    } catch (error) {
      show('feedback', error.message)
      focus('feedback')
    }
  }

  quick.forEach(button => {
    button.onclick = event => guarded(async () => {
      if (event.detail > 1) return
      const entry = {choice:button.dataset.choice, start:parseTime($('from').value),
        end:parseTime($('to').value), note:$('note').value.trim()}
      if (editing === null) await change({type:'add', entry}, '记入')
      else await change({type:'edit', id:editing, entry}, '修改')
    })
  })
  fields.forEach(id => { $(id).oninput = () => { show('feedback', ''); entryControls() } })

  $('rows').onclick = event => guarded(async () => {
    const btn = event.target.closest('button')
    if (!btn || btn.disabled || !requireReady()) return
    const id = Number(btn.dataset.id)
    const type = btn.dataset.type
    if (type === 'edit') {
      const row = view.rows.find(r => r.id === id)
      editing = id
      $('from').value = ledger.clock(row.start)
      $('to').value = ledger.clock(row.end)
      $('note').value = row.note
      $('detail').open = true
      show('feedback','')
      entryControls()
      renderRows(id)
      focus('entryHeading')
    } else await change({type:'move', id, delta:type === 'up' ? -1 : 1}, '移动')
  })
  for (const type of ['undo', 'redo']) {
    $(type).onclick = () => guarded(async () => {
      if (requireReady()) await change({type}, type === 'undo' ? '撤销' : '重做')
    })
  }

  async function discard() {
    if (busy) return
    let ok = false
    await exclusive(async () => {
      ok = await ask('放弃还没记入的修改？', '已记入的回合会原样保留。', '放弃修改')
    })
    if (ok) {
      const id = editing
      clearEntry()
      entryControls()
      renderRows(id)
      focus('entryHeading')
    }
  }
  $('cancelEdit').onclick = $('discard').onclick = discard

  $('open').onclick = () => {
    if (!busy && !book) $('file').click()
  }
  $('file').onchange = async () => {
    const file = $('file').files[0]
    $('file').value = ''
    if (busy || book || !file) return
    show('configError','')
    let approved
    await exclusive(async () => {
      try {
        if (file.size > 2097152) throw new Error('size')
        const data = new TextDecoder('utf-8', {fatal:true, ignoreBOM:true}).decode(await file.arrayBuffer())
        const next = await ledger.unpack(data)
        const v = ledger.project(next)
        const details = configSummary(v.config) + '\n' + v.rows.length + ' 个回合 · 修订 ' + v.rev +
          ' · ' + scoreText(v) + '\n工作稿 ' + next.id + '\n\n确认后将放弃未提交的新局设置。'
        if (await ask('打开这个工作稿？', details, '打开工作稿')) approved = next
      } catch {
        show('configError', '无法打开。请使用逐分本下载的完整 JSON 工作稿，大小不超过 2 MiB。')
      }
    })
    if (approved && !book) {
      display(approved)
      status('已打开核验过文件格式和摘要的工作稿。请自行确认来源与版本。')
    } else focus('open')
  }

  async function download(editable) {
    if (busy || !book || !requireReady()) return
    let message, failed = false
    await exclusive(async () => {
      try {
        const data = editable ? await ledger.pack(book) : '\ufeff' + ledger.text(book)
        const a = node('a')
        const stamp = crypto.randomUUID().slice(0, 8)
        a.download = '羽迹-' + (editable ? '逐分工作稿' : '逐分表') + '-r' + view.rev + '-' + stamp +
          (editable ? '.json' : '.txt')
        const blob = new Blob([data], {type:editable ? 'application/json' : 'text/plain;charset=utf-8'})
        const url = URL.createObjectURL(blob)
        try {
          a.href = url
          document.body.append(a)
          a.click()
        } finally {
          a.remove()
          setTimeout(() => URL.revokeObjectURL(url), 60000)
        }
        message = editable ? '已请求下载工作稿。请确认文件可用后再离开。' :
          '已请求下载逐分表。要继续修改，请另外下载工作稿。'
      } catch {
        failed = true
        message = '无法导出，请保留当前页面并重试。'
      }
    })
    status(message, failed)
  }
  $('download').onclick = () => download(true)
  $('export').onclick = () => download(false)
  window.addEventListener('beforeunload', event => {
    if (book || busy || setupTouched) {
      event.preventDefault()
      event.returnValue = true
    }
  })
  document.addEventListener('keydown', event => {
    if (event.repeat && ['Enter',' '].includes(event.key) && event.target.closest('button')) event.preventDefault()
  })
  setupNote()
  $('jsWarning').hidden = true
})()

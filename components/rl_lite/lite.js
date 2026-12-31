'use strict'
;(() => {
  const $ = id => document.getElementById(id)
  const book = globalThis.RallyBook
  const types = {A: '我方得分', B: '对方得分', pending: '待确认', replay: '不计分', let: '重发'}
  const servers = {'':'原发球方待核', A:'我方发球', B:'对方发球'}
  const config = {initial: [0, 0], target: 21, mode: 'unknown', game: null}
  let draft = null, media = null, mark = null, until = null, scanning = null
  let saved = null, requested = null, busy = false
  let savedScan = null, saving = null
  let hasProgressFile = false
  let timing = null, searchingAll = false
  let review = null, pointGuard = null
  let area = null, selecting = null, more = false
  let walks = [], repeats = [], candidates = []
  let openingScan = null
  const project = () => draft ? book.project(draft) : {rows: [], points: [0, 0], begin:0}
  // Selecting a video creates a clean, temporary book. Only an opened or
  // confirmed progress file gives a prior scan that must survive leaving.
  const scanChanged = () => hasProgressFile && candidates !== savedScan
  const dirty = () => draft !== saved || scanChanged()
  const now = () => Math.min(media.end, Math.floor(media.player.currentTime * 1000))
  const stamp = t => book.clock(t).split('.')[0].replace(/^0:/, '')
  const boundary = t => book.clock(t).replace(/^0:/, '').replace(/\.?0+$/, '')
  const length = t => (t / 1000).toFixed(1) + ' 秒'
  const excluded = row => row.choice === 'replay' || row.choice === 'let'

  // A corrected point or undo can move or remove the winning point.
  // Always take its time from the current ledger, never from a row index.
  function gameEnd(v) {
    return v.rows.find(r => r.id === v.terminal)?.end ?? v.finish ?? v.limit ?? null
  }
  function nextStart(v) {
    const end = gameEnd(v)
    // Old progress can include a pending row or a replay after match point.
    // Never let that same time span become part of another game.
    if (!media || end == null || end >= media.end || v.rows.at(-1)?.end > end) return null
    return end
  }
  const needsSave = () => dirty() || candidates !== savedScan
  function canSwitch() {
    return !busy && !review && !selecting && !timing && !scanning && mark === null && pointGuard === null
  }
  function fitsVideo(v, duration, lastScan = 0) {
    return v.begin < duration &&
      Math.max(v.rows.at(-1)?.end ?? 0, v.finish ?? 0, v.limit ?? 0, lastScan) <= duration
  }
  function scanLabel(v) {
    if (v.limit != null) {
      const start = v.begin ? boundary(v.begin) + ' – ' : '到 '
      return start + boundary(gameEnd(v)) + ' 找球并核分'
    }
    return v.begin ? '从 ' + boundary(v.begin) + ' 找球并核分' : '整段找球并核分'
  }
  function inGame(row, end) { return end === null || row.end <= end }

  function element(tag, text) {
    const el = document.createElement(tag)
    el.textContent = text
    return el
  }
  function say(text, error = false) {
    $('status').textContent = text
    $('status').classList.toggle('error', error)
  }
  function progress(v = project()) {
    const locked = busy || !!timing || !!review || searchingAll || !!selecting
    const options = !!media && !timing && !review && !searchingAll && !selecting
    $('playTools').hidden = !!selecting
    $('courtSetup').hidden = !selecting
    $('moreScan').hidden = !options
    $('moreScan').disabled = $('selectCourt').disabled = $('clearCourt').disabled = locked || !!scanning
    $('moreScan').setAttribute('aria-expanded', String(options && more))
    $('moreScan').textContent = more ? '收起' : '更多'
    $('searchTools').hidden = !options || !more
    $('startGame').disabled = $('clearStart').disabled = locked || !!scanning || mark !== null || !media
    $('clearStart').hidden = !v.begin || v.begin === v.config.previousEnd
    $('clearStart').textContent = v.config?.previousEnd ? '恢复到上一局末' : '取消本局起点'
    $('limitGame').hidden = v.finish != null
    $('limitGame').disabled = $('clearLimit').disabled = $('startGame').disabled
    $('clearLimit').hidden = v.limit == null
    if (!searchingAll) $('fullScan').textContent = scanLabel(v)
    $('selectCourt').textContent = area ? '重选场地' : '框选场地'
    $('clearCourt').hidden = !options || !area
    $('fullScan').hidden = !media || !!timing || !!review
    $('fullScan').disabled = busy || !!selecting || !media || (!!scanning && !searchingAll) || mark !== null
    $('scan').hidden = searchingAll
    const framing = !$('boardCanvas').hidden
    if (media) media.player.inert = framing
    for (const id of ['back', 'forward', 'rate', 'reviewAgain']) $(id).disabled = busy || !media || framing
    for (const id of ['scan', 'scanHere', 'highlight', 'issue']) {
      $(id).disabled = locked || !media
    }
    $('let').hidden = !media
    const blocked = !media || busy || !!timing || searchingAll || framing || pointGuard !== null
    for (const id of ['mark', 'A', 'B', 'pending', 'let']) $(id).disabled = blocked
    const pause = !!review?.checkGap
    const suspect = needsComparison() || pause
    if (pause) $('mark').disabled = $('pending').disabled = true
    if ($('clearEnd')) $('clearEnd').disabled = locked || !!scanning
    if (suspect) $('A').disabled = $('B').disabled = $('let').disabled = true
    for (const id of ['splitRally','joinRally','lookBreak','boardBreak']) {
      const button = $(id)
      if (button) button.disabled = !review || suspect || review.comparing || blocked
    }
    if (review?.comparing) $('mark').disabled = $('pending').disabled = true
    $('repeatHint').hidden = !suspect
    $('repeatHint').inert = pointGuard !== null || busy
    $('selectBoard').parentElement.hidden = suspect
    $('reviewBox').hidden = !review
    $('issue').hidden = !v.pending || !!review
    $('pending').textContent = review ? '跳过' : '待确认'
    $('scanHere').hidden = !media || media.end <= 600000 || !!scanning
    $('timing').hidden = !timing
    for (const id of ['reset', 'pick', 'restore']) $(id).disabled = locked
    $('save').disabled = $('export').disabled = locked || !draft
    $('undo').disabled = locked || !v.canUndo
    $('redo').disabled = locked || !v.canRedo
    const start = nextStart(v)
    const checking = requested && requested.copy === draft && requested.scan === candidates && needsSave()
    const advance = checking && requested.advance === media && start !== null
    $('nextTools').hidden = start === null || locked
    $('openingHint').hidden = !$('openingHint').childElementCount || !canSwitch()
    $('nextGame').disabled = start === null || !canSwitch() || saving?.copy === draft
    if (start !== null) {
      $('nextGame').textContent = advance ? '重新下载进度' : needsSave() ? '保存本局并继续' : '接着核下一局'
      $('nextSummary').textContent = '下一局从 ' + boundary(start) + ' 开始，比分归零。'
    }
    $('confirmSave').textContent = advance ? '已保存，开始下一局' : '已确认 JSON 下载成功'
    $('confirmSave').hidden = !checking || locked
    $('confirmSave').disabled = !!advance && !canSwitch()
    $('state').hidden = !$('confirmSave').hidden
    $('reset').hidden = !draft
    $('state').textContent = busy ? '正在处理…' : draft !== saved ? '进度未保存'
      : scanChanged() ? '查找结果未保存' : draft ? '本机复盘' : '仅在本机处理'
    $('state').classList.toggle('dirty', dirty())
    $('mark').textContent = review ? '不计分' : mark === null ? '标记起点' : '取消起点'
    $('spanTime').textContent = review?.full && !review.queue[review.index]?.id ? '跳过不记分，退出后可重新查找'
      : review ? '跳过的球留待下次核对'
      : mark === null ? '默认回看最近 8 秒' : '从 ' + stamp(mark) + ' 开始'
    $('rows').inert = $('clips').inert = locked
    $('gapList').inert = locked || !!scanning || mark !== null
    $('gapList').hidden = !media || !!review || !$('gapRows').childElementCount
    $('walkList').inert = locked || !!scanning
    $('walkList').hidden = !!review || !$('walkRows').childElementCount
  }

  // Keep scan suggestions separate from the editable ledger. Filtering
  // against the current intervals also handles corrections and undo.
  // A prior scan may include warm-up or a suggestion that straddles the
  // selected start. Keep the original times for undo and clip only the view.
  function fromStart(rows,begin) {
    if (!begin) return rows
    return rows.filter(r=>r.end>begin).map(r=>r.start<begin ? {...r,start:begin} : r)
  }
  function missing(v) {
    if (!candidates.length) return []
    // A selected limit can trim the last clip for replay. Let the gap
    // detector see its original duration before applying the view boundary.
    const selected = v.limit != null && !v.terminal
    return RallyMotion.reportGaps(candidates,v.rows,v.begin,gameEnd(v),selected)
  }

  function analyze(v) {
    const gaps = missing(v)
    let gap = 0
    const [a, b] = v.points
    const streak = {A: 0, B: 0}
    let prev, n = 0, loss = null, longest = null
    for (const r of v.rows) {
      while (gap < gaps.length && gaps[gap].end <= r.start) {
        prev = null
        gap++
      }
      if (excluded(r)) continue
      if (r.choice === 'pending') { prev = null; continue }
      if (!longest || r.end - r.start > longest.end - longest.start) longest = r
      n = prev === r.choice ? n + 1 : 1
      prev = r.choice
      if (n > streak[prev]) {
        streak[prev] = n
        if (prev === 'B') loss = r
      }
    }
    const metrics = [
      ['我方得分率', a + b ? Math.round(100 * a / (a + b)) + '%' : '—'],
      ['我方最多连得', streak.A + ' 分'], ['我方最多连失', streak.B + ' 分'],
      ['最长记录片段', longest ? length(longest.end - longest.start) : '—']
    ]
    let message = '记下第一球后，这里会显示得分统计和建议回看的片段。'
    if (loss) {
      message = (streak.B > 1 ? '连续丢掉 ' + streak.B + ' 分，先看这段连失的最后一球' : '先看第一次丢分') +
        '（' + stamp(loss.start) + '）。对照来球，观察击球后是否及时回位。下次练习可把击球和回位连起来做。'
    } else if (longest) {
      message = '回看 ' + stamp(longest.start) + ' 的得分片段，找出创造主动的那一拍，下次练习试着复现。'
    } else if (v.pending) message = '还没有确认得分。请在逐球回看中选择得分方。'
    if (gaps.length) {
      message += ' 另有 ' + gaps.length + ' 段未核，首段从 ' + boundary(gaps[0].start) + ' 开始。'
      message += gaps.some(g=>g.rest)
        ? '长段空档可能仍属同一球。请先回看，连分不跨未核片段。'
        : '重新找球可补核，连分不跨未核片段。'
    }
    if (v.pending) message += ' 待确认的 ' + v.pending + ' 球暂不计分，连分分开计算。'
    if (v.begin) message += ' 本局起点 ' + boundary(v.begin) + '，时间沿用原录像。'
    if (v.limit != null) {
      message += ' 选定的本局终点 ' + boundary(v.limit) + '，后段不计入本局。'
      if (v.terminal) message += ' 得胜球结束 ' + boundary(gameEnd(v)) + '。'
    }
    if (v.finish != null) message += ' 手动局末 ' + boundary(v.finish) + '，后段不计入本局。'
    if (v.terminal) message += v.after ? ' 已超过 21 分制的局末，请检查是否混入下一局。' : ' 按已记分数已到局末。'
    const lets = v.rows.filter(r => r.choice === 'let')
    if (lets.length) {
      const unknown = lets.filter(r => !r.server).length
      message += ' 重发 ' + lets.length + ' 次，比分不变，由原发球员继续发球。'
      if (unknown) message += ' 其中 ' + unknown + ' 次原发球方待核。'
    }
    // Session counters cover only the last pass. This total always follows
    // the saved rows, including earlier decisions and unscored records.
    const counts = ['本局共 ' + v.rows.length + ' 条记录', '计分 ' + (a+b) + ' 条']
    const ignored = v.rows.filter(r => r.choice === 'replay').length
    if (lets.length) counts.push('重发 ' + lets.length + ' 条')
    if (ignored) counts.push('不计分 ' + ignored + ' 条')
    if (v.pending) counts.push('待确认 ' + v.pending + ' 条')
    return {metrics, message, gaps, total:counts.join('，') + '。', focus: loss || longest}
  }

  // Row handlers capture one revision. Never apply a detached row to
  // the current draft, even if its stable rally id still exists.
  function currentControl(control) {
    const rows = $('rows')
    return rows.contains(control) && !rows.inert && !control.disabled
  }

  // Store an original side only when explicitly confirmed. The previous
  // recorded point can precede missing or skipped rallies.
  function serviceControl(row, pos) {
    const label = element('label', '原发球员重发')
    label.className = 'service'
    const select = document.createElement('select')
    select.className = 'server'
    select.setAttribute('aria-label', '第 ' + pos + ' 条记录的原发球方')
    for (const [side, text] of Object.entries(servers)) select.add(new Option(text, side))
    select.value = row.server || ''
    select.onchange = () => {
      if (!currentControl(select) || select.value === (row.server || '')) return
      const {start, end, choice, note} = row
      const entry = {start, end, choice, note}
      if (select.value) entry.server = select.value
      if (!change({type:'edit', id:row.id, entry})) select.value = row.server || ''
    }
    label.append(select)
    return label
  }

  function render() {
    const v = project()
    progress(v)
    $('empty').hidden = !!media
    $('prompt').textContent = draft && !media ? '再选原录像，继续回看' : '拖入一段比赛录像'
    $('filename').textContent = media ? media.name : draft ? '已打开进度' : '开始一局复盘'
    $('home').textContent = v.points[0]
    $('away').textContent = v.points[1]
    $('count').textContent = '已记 ' + v.rows.filter(r => !excluded(r)).length + ' 球'
    $('issue').textContent = v.pending ? v.pending + ' 球待确认' : ''
    const rows = $('rows')
    const top = rows.scrollTop
    rows.replaceChildren()
    if (!v.rows.length) {
      const p = element('p', '记下的每一球都可以点开回看、改判')
      p.className = 'blank'
      rows.append(p)
    }
    v.rows.slice().reverse().forEach((row, i) => {
      const pos = v.rows.length - i
      const line = document.createElement('div')
      line.className = 'game'
      line.dataset.id = row.id
      const play = element('button', '▶ ' + stamp(row.start))
      play.disabled = !media
      play.title = '回看 ' + length(row.end - row.start)
      play.onclick = () => { if (currentControl(play)) replay(row) }
      const edit = document.createElement('select')
      edit.setAttribute('aria-label', '第 ' + pos + ' 条记录的结果')
      for (const [code, label] of Object.entries(types)) edit.add(new Option(label, code))
      edit.value = row.choice
      edit.onchange = () => {
        if (!currentControl(edit) || edit.value === row.choice) return
        const {start, end, note} = row
        if (!change({type: 'edit', id: row.id, entry: {choice: edit.value, start, end, note}})) {
          edit.value = row.choice
        }
      }
      const adjust = element('button', '调时间')
      adjust.className = 'adjust'
      adjust.setAttribute('aria-label', '调整第 ' + pos + ' 条记录的时间')
      adjust.disabled = !media
      adjust.onclick = () => { if (currentControl(adjust)) beginTiming(row, pos) }
      line.append(element('small', '#' + pos), play, adjust, edit, element('b', row.score.join('∶')))
      if (row.choice === 'let') line.append(serviceControl(row, pos))
      rows.append(line)
    })
    rows.scrollTop = top
    const report = analyze(v)
    const unfinished = []
    if (v.pending) unfinished.push(v.pending + ' 球待确认')
    if (report.gaps.length) unfinished.push(report.gaps.length + ' 段未核')
    $('nextNotice').textContent = unfinished.length ? '本局还有' + unfinished.join('、') + '，可用本局进度补记。' : ''
    $('nextNotice').hidden = !unfinished.length
    $('metrics').replaceChildren(...report.metrics.map(([label, value]) => {
      const item = element('div', label)
      item.append(element('b', value))
      return item
    }))
    $('insight').textContent = (v.rows.length ? report.total : '') + report.message
    $('clearEnd')?.remove()
    if (v.finish != null) {
      const clear = element('button','取消手动局末')
      clear.id = 'clearEnd'
      clear.disabled = busy || !!timing || !!review || !!selecting || !!scanning
      clear.onclick = () => {
        if (clear.disabled || clear !== $('clearEnd') || scanning || selecting || review || timing) return
        if (change({type:'finish',end:null})) say('已取消手动局末。可重新整段找球，原记录保留。')
      }
      $('insight').after(clear)
    }
    $('highlight').hidden = !report.focus || !media
    $('highlight').onclick = () => replay(report.focus)
    showGaps(report.gaps)
    showWalks(v)
  }

  function locate(id) {
    const row = $('rows').querySelector('[data-id="' + id + '"]')
    if (row) {
      row.classList.add('current')
      $('rows').scrollTop += row.getBoundingClientRect().top - $('rows').getBoundingClientRect().top
    }
  }

  function change(action, session = null) {
    if (busy || !draft || timing || selecting || session !== review) return false
    try {
      const next = book.apply(draft, draft.ops.length, action)
      const before = project(), after = book.project(next)
      const end = gameEnd(before)
      if (action.type !== 'undo' && action.type !== 'redo') {
        // Old drafts can contain late scores. Allow repairs, never a new one.
        const added = action.type === 'add' || action.type === 'insert'
        const lateEdit = action.type === 'edit' && action.id !== before.terminal &&
          !inGame(action.entry,end) && ['A','B','let'].includes(action.entry.choice)
        if (after.after > before.after || (added && !inGame(action.entry,end)) || lateEdit) {
          throw new Error('这会把记录排到局末之后。请先核对本局最后一球。')
        }
      }
      if (media && !fitsVideo(after, media.end)) {
        throw new Error('这条记录超过当前画面范围，请核对原录像。')
      }
      if (gameEnd(after) !== end || after.begin !== before.begin) stopScan()
      if (after.begin !== before.begin || after.limit !== before.limit) repeats = []
      $('openingHint').replaceChildren()
      draft = next
      setResult('')
      requested = null
      mark = until = null
      render()
      if (action.type === 'add') $('rows').scrollTop = 0
      if (action.type === 'insert') locate(draft.ops.length)
      if (action.type === 'edit') locate(action.id)
      say(action.type === 'add' ? '已记下。按播放继续，或在逐球回看里改判。' : '已按最新记录更新比分和报告。')
      return true
    } catch (e) { say(e.message, true); return false }
  }

  function frameReady() {
    if (!media || busy || selecting) return false
    const v = media.player
    if (v.seeking || v.readyState < 2 || v.error) {
      say('画面还在定位，请看到这球的画面后再操作。', true)
      return false
    }
    return true
  }

  function validRange({start, end, id}) {
    if (!media || start < 0 || end > media.end) {
      say('片段超过当前画面范围，请核对录像。', true)
      return false
    }
    if (start >= end) {
      say('终点需要晚于起点，请重新定位。', true)
      return false
    }
    const {rows,begin,limit} = project()
    if (limit != null && end > limit) {
      say('超出本局终点，请在「更多」中调整。', true)
      return false
    }
    if (start < begin) {
      say('早于本局起点，可在「更多」中调整。', true)
      return false
    }
    const index = rows.findIndex(r => r.id !== id && start < r.end && r.start < end)
    if (index >= 0) {
      say('与第 ' + (index + 1) + ' 条记录重叠。同一球请点「调时间」，漏记的球请在空档补入。', true)
      return false
    }
    return true
  }

  function recordPoint(entry) {
    if (!validRange(entry)) return
    const type = entry.start < (project().rows.at(-1)?.end || 0) ? 'insert' : 'add'
    if (change({type, entry})) {
      if (entry.choice === 'pending') say('已记为待确认。回看后在逐球记录中选择得分方。')
      else if (entry.choice === 'let') say('已记重发，比分不变。可在逐球回看里选原发球方。')
      else if (type === 'insert') say('已按时间补入，后面的比分和报告已更新。')
    }
  }

  function point(choice) {
    if (review) return confirmPoint(choice)
    if (timing || !frameReady()) return
    media.player.pause()
    const end = now()
    const {rows,begin} = project()
    if (end <= begin && begin) return say('请播放到本局起点之后再记分。', true)
    const last = rows.at(-1)?.end ?? begin
    if (end <= last && mark === null) {
      return say('已记的球请直接改判。补记漏球时，先到空档标记起点。', true)
    }
    const start = mark ?? Math.max(last, end - 8000)
    if (start >= end) return say('请播放到这球结束再记分。', true)
    recordPoint({choice, start, end, note: mark === null ? '快捷回看' : '已标起点'})
  }

  // Review a snapshot of the pending IDs in time order. A skip consumes
  // this turn only. The entry in the saved game is still pending.
  function guardButtons() {
    clearTimeout(pointGuard)
    pointGuard = setTimeout(() => {
      pointGuard = null
      progress()
    }, 650)
  }

  function endReview() {
    if (!review) return
    RallyScore.reset()
    media.player.pause()
    const session = review
    const confirmed = session.confirmed
    review = until = null
    $('repeatHint').replaceChildren()
    $('lookBreak')?.remove()
    $('splitRally')?.remove()
    $('joinRally')?.remove()
    guardButtons()
    const v = project()
    render()
    if (session.full) {
      const end = gameEnd(v)
      const later = end === null ? 0 : session.queue.slice(session.index).filter(r=>!inGame(r,end)).length
      const remaining = session.queue.length - session.index - later
      const walkCount = unreviewedWalks(v.rows,v).length
      const summary = (area ? '仅找框内 · ' : '') + (end === null ? '已查到片尾' :
        (v.limit != null ? '核分到 ' : '本局局末 ') + boundary(end)) +
        ' · 本次已核对 ' + confirmed + ' 条 · 跳过 ' +
        (session.index - confirmed) + ' 条' + (remaining ? ' · 未核 ' + remaining + ' 条' : '') +
        (later ? ' · 局末后 ' + later + ' 段未核分' : '') +
        (walkCount ? ' · 另有疑似走动 ' + walkCount + ' 段待查看' : '')
      setResult(summary + '。仅统计手动确认的得分，查找可能有遗漏。')
      if (!remaining) (walkCount ? $('walkList') : $('fullResult')).scrollIntoView({block:'nearest'})
      say(summary + '。可保存进度或导出报告。')
      return
    }
    say('已核对 ' + confirmed + ' 球。' + (v.pending ? '仍有 ' + v.pending + ' 球待确认，比分暂记。' : '已回到普通记分。'))
  }

  // A prior mark takes precedence over the scan. A still-pending record
  // can get a temporary comparison without changing its id, note or timing.
  function withReference(row) {
    if (!row.id) return row
    const match = repeats.find(part => part.repeatOf.end <= row.start &&
      Math.min(row.end,part.end)-Math.max(row.start,part.start) >=
        Math.min(row.end-row.start,part.end-part.start)/2)
    return match ? {...row,repeatOf:match.repeatOf} : row
  }

  function needsComparison() {
    const row = review?.queue[review.index]
    return !!row?.repeatOf && review.allowed !== row
  }

  function offerComparison(row) {
    RallyScore.pause()
    const session = review
    const box = $('repeatHint')
    const original = element('button','▶ 对照 ' + stamp(row.repeatOf.start))
    const distinct = element('button','这是新球')
    original.id = 'originalClip'
    distinct.id = 'newRally'
    const active = () => review===session && session.queue[session.index]===row &&
      needsComparison() && box.contains(original) && !box.inert
    original.onclick = () => {
      if (!active()) return
      session.comparing = true
      progress()
      replay(row.repeatOf)
      say('正在看前一次的画面。点上方候选时间回到本次。')
    }
    distinct.onclick = () => {
      if (!active()) return
      session.allowed = row
      reviewNext()
    }
    box.replaceChildren(element('p','疑似回放 · 同一球选「不计分」'),original,distinct)
    say('请对照前一次画面。不同的球点「这是新球」再记分，看不清可跳过。')
  }

  // Splitting creates two pending rows in a single revision. Keep both
  // even if the reviewer exits immediately or skips one on this pass.
  function offerSplit(row) {
    if (row.end - row.start < 1000) return
    const session = review
    const button = element('button', '从这里拆成两球')
    button.id = 'splitRally'
    button.title = '拖到两球之间，前后各留至少半秒'
    button.disabled = true
    button.onclick = () => {
      if (review !== session || session.queue[session.index] !== row || $('splitRally') !== button ||
          button.disabled || pointGuard !== null || session.comparing || needsComparison() ||
          !$('boardCanvas').hidden || !frameReady()) return
      const {start, end} = row
      media.player.pause()
      const cut = now()
      if (cut < start || cut > end) return say('请先回到当前片段，再定位到两球之间。', true)
      const v = project()
      if (v.terminal && v.rows.find(r => r.id === v.terminal).end <= start) {
        return say('已到局末，请核对是否属于同一局。', true)
      }
      if (!change({type:'split', id:row.id ?? null, start, cut, end}, session)) return
      const rows = project().rows
      const first = rows.findIndex(r => r.start === start)
      session.queue.splice(session.index, 1, ...rows.slice(first, first+2).map(withReference))
      session.allowed = null
      reviewNext()
      if (!needsComparison()) say('已拆成两球，先核对前一球。拆错了可退出核分后撤销。')
    }
    $('playTools').prepend(button)
    if (session.full && !row.id && !row.repeatOf && !row.walk &&
        row.end-row.start>30000 && Number.isSafeInteger(row.splitAt) &&
        row.splitAt>=row.start+500 && row.splitAt<=row.end-500) {
      const look=element('button','看停顿 ' + boundary(row.splitAt))
      look.id='lookBreak'
      look.title='暂停在可能的分界处，不会自动拆球'
      look.disabled=true
      look.onclick=()=>{
        if (review!==session || session.queue[session.index]!==row || $('lookBreak')!==look ||
            look.disabled || pointGuard!==null || session.checkGap || session.comparing ||
            needsComparison() || !$('boardCanvas').hidden || !frameReady()) return
        media.player.pause()
        until=row.end
        media.player.currentTime=row.splitAt/1000
        guardButtons()
        progress()
        say('这里可能有停顿。可以微调，确定是两球再点「从这里拆成两球」。')
      }
      button.before(look)
    }
  }

  // The two suggestions are transient. Save only the user's combined
  // interval, as one ordinary pending entry that can be undone in one step.
  function offerJoin(row) {
    const session = review
    const next = session.queue[session.index+1]
    if (!session.full || !RallyMotion.canJoin(row,next)) return
    const button = element('button', '与下一段合为一球')
    button.id = 'joinRally'
    button.title = '连看至 ' + boundary(next.end) + '，确认前不计分'
    button.disabled = true
    button.onclick = () => {
      if (review !== session || session.queue[session.index] !== row ||
          session.queue[session.index+1] !== next || $('joinRally') !== button ||
          button.disabled || pointGuard !== null || session.comparing || needsComparison() ||
          !$('boardCanvas').hidden || !frameReady()) return
      const start = row.start, end = next.end
      if (now() < start-1 || now() > row.end) {
        return say('请先回到当前片段，再合并下一段。', true)
      }
      const v = project()
      if (v.terminal && v.rows.find(r => r.id === v.terminal).end <= start) {
        return say('已到局末，请核对是否属于同一局。', true)
      }
      if (draft.ops.length+2 > book.maxOps) return say('剩余修订次数不足以合并后核分，本次未修改。', true)
      const entry = {start, end, choice:'pending', note:'手动合并'}
      if (!validRange(entry)) return
      media.player.pause()
      const type = start < (v.rows.at(-1)?.end || 0) ? 'insert' : 'add'
      if (!change({type,entry},session)) return
      const merged = project().rows.find(r => r.id === draft.ops.length)
      session.queue.splice(session.index,2,merged)
      reviewNext()
      say('已合为一球。看完再确认得分，合错了可退出核分后撤销。')
    }
    $('playTools').append(button)
  }

  // Only offer a cut before a new candidate, never inside a saved game.
  function longGap(row,v) {
    if (!review.full || row.id || review.continued === row || gameEnd(v) !== null) return null
    // Most adjacent clips are close together. Avoid rebuilding the gap list.
    if (row.start - Math.max(review.skipped?.end ?? 0,v.rows.at(-1)?.end ?? 0) < 60000) return null
    return RallyMotion.breakBefore(row,review.skipped,v.rows,missing(v),
      unreviewedWalks(v.rows,v),review.skippedPlay)
  }

  function offerBreak(row,v) {
    RallyScore.pause()
    const session = review
    const box = $('repeatHint')
    const end = session.checkGap
    const labelled = v.points.some(Boolean)
    const action = {type:labelled && end===v.rows.at(-1)?.end ? 'finish' : 'limit',end}
    const resume = element('button','仍是本局')
    const finish = element('button','核到 ' + boundary(end))
    resume.id = 'sameGame'
    finish.id = 'endGame'
    const active = () => review === session && session.checkGap === end && session.queue[session.index] === row &&
      !box.inert && box.contains(finish) && !busy && pointGuard === null && draft.ops.length === v.rev
    resume.onclick = () => {
      if (!active()) return
      session.continued = row
      reviewNext()
    }
    finish.onclick = () => {
      if (!active()) return
      if (change(action,session)) endReview()
    }
    const question = labelled ? '还是同一局吗？' : '要继续核分吗？'
    box.replaceChildren(element('p','间隔至少一分钟，' + question),resume,finish)
    say('如已换局或开始训练，点「' + finish.textContent + '」。之前跳过的片段仍可补核。')
  }

  function reviewNext() {
    if (review.index === review.queue.length) return endReview()
    const row = review.queue[review.index]
    const v = project()
    if (!inGame(row,gameEnd(v))) return endReview()
    review.comparing = false
    review.checkGap = longGap(row,v)
    $('repeatHint').replaceChildren()
    $('lookBreak')?.remove()
    $('splitRally')?.remove()
    $('joinRally')?.remove()
    guardButtons()
    progress()
    $('reviewTitle').textContent = '核分 ' + (review.index + 1) + ' / ' + review.queue.length
    const entries = v.rows.slice()
    const pos = entries.findIndex(r => r.id === row.id)
    const label = pos < 0 ? '候选' : '第 ' + (pos + 1) + ' 条'
    $('reviewAgain').textContent = '▶ ' + label + '　' + boundary(row.start) + ' – ' + boundary(row.end)
    $('rows').querySelector('.current')?.classList.remove('current')
    if (pos >= 0) locate(row.id)
    const long = row.end - row.start > 30000
    say(long ? '这段可能含多球。拖到两球之间，点「从这里拆成两球」。'
      : '看完这球，点得分方。重复画面选「不计分」，看不清可跳过。')
    replay(row)
    if (review.checkGap) return offerBreak(row,v)
    if (needsComparison()) return offerComparison(row)
    offerSplit(row)
    offerJoin(row)
    // Include unrecorded neighbours only in the in-memory scoreboard view.
    // Skipped evidence must prevent a misleading suggestion on the next rally.
    if (review.full) {
      const next = review.queue[review.index + 1]
      if (!row.id) entries.push({...row, id:-1, choice:'pending'})
      if (next && !next.id) entries.push({...next, id:-2, choice:'pending'})
      if (review.skipped) entries.push({...review.skipped, id:-3, choice:'pending'})
    }
    // Suspected walks might be real rallies. Never read through an unresolved
    // gap or let the preceding rally sample a later scoreboard change.
    const gaps = unreviewedWalks(entries.filter(r=>r.id>0))
    // An earlier skipped candidate may have been saved before reopening.
    // Include neighbouring evidence for reading only, never for scoring.
    const unrecorded=missing(v)
    const priorGap=unrecorded.findLast(g=>g.end<=row.start)
    const nextGap=unrecorded.find(g=>g.start>=row.end)
    if (priorGap) entries.push({...priorGap,id:-6,choice:'pending'})
    if (nextGap) entries.push({...nextGap,id:-7,choice:'pending'})
    const before = gaps.findLast(g=>g.end<=row.start)
    const after = gaps.find(g=>g.start>=row.end)
    if (before) entries.push({...before, id:-4, choice:'pending'})
    if (after) entries.push({...after, id:-5, choice:'pending'})
    entries.sort((a,b) => a.start - b.start)
    RallyScore.show(media, row.id || -1, entries, progress, (time,divider) => {
      if (divider && (!review || review.queue[review.index]!==row || pointGuard!==null ||
          review.comparing || review.checkGap || needsComparison() || !$('boardCanvas').hidden ||
          !frameReady() || time<row.start+500 || time>row.end-500)) return
      until = divider ? row.end : null
      media.player.pause()
      media.player.currentTime = time / 1000
      if (divider) {
        guardButtons()
        progress()
        $('screen').scrollIntoView({block:'nearest'})
        say('翻分可能有延迟。可拖动微调，确认分界后点「从这里拆成两球」。')
      } else say('正在查看记分牌依据。点核分框里的回合时间，回看这球后再确认。')
    },gameEnd(v) ?? media.end,!!row.repeatOf)
  }

  function confirmPoint(choice) {
    if (!review || pointGuard !== null || busy || !$('boardCanvas').hidden) return
    const session = review
    const row = session.queue[session.index]
    if (session.checkGap || session.comparing || (needsComparison() && choice!=='replay' && choice!=='pending')) return
    if (choice !== 'pending') {
      if (!frameReady()) return
      const {id, start, end, note} = row
      if (now() < start - 1 || now() > end) {
        return say('已离开这球的画面，请点核分下的时间重新回看。', true)
      }
      media.player.pause()
      if (id) {
        if (!change({type:'edit', id, entry:{start, end, choice, note}}, session)) return
      } else {
        if (!session.full || !validRange(row)) return
        const type = start < (project().rows.at(-1)?.end || 0) ? 'insert' : 'add'
        const memo = choice==='replay' && row.repeatOf ? '运动片段 · 对照 ' + stamp(row.repeatOf.start) : '运动片段'
        if (!change({type, entry:{start, end, choice, note:memo}}, session)) return
      }
      session.confirmed++
    } else if (!row.id) {
      // A later skipped replay moves the gap but does not erase evidence
      // that we already reviewed an ordinary candidate in this session.
      if (!needsComparison()) session.skippedPlay = true
      session.skipped = row
    }
    session.index++
    reviewNext()
  }

  $('issue').onclick = () => {
    if (busy || timing || review || !media) return
    const v = project(), end = gameEnd(v)
    const queue = v.rows.filter(r => r.choice === 'pending' && inGame(r,end)).map(withReference)
    if (!queue.length) return say('待确认记录在局末之后。请先核对本局最后一球。')
    if (scanning) stopScan()
    mark = null
    review = {queue, index:0, confirmed:0}
    reviewNext()
  }
  $('exitReview').onclick = endReview
  $('reviewAgain').onclick = () => {
    if (!review) return
    if (review.comparing) return reviewNext()
    replay(review.queue[review.index])
  }

  function beginTiming(row, pos) {
    if (timing || !frameReady()) return
    if (scanning) stopScan()
    until = null
    media.player.pause()
    timing = {...row}
    $('timeTitle').textContent = '调整第 ' + pos + ' 条记录'
    $('timeStart').textContent = book.clock(row.start)
    $('timeEnd').textContent = book.clock(row.end)
    progress()
    $('setStart').focus()
    say('应用前可先试看。原来的判定和备注都会保留。')
  }
  for (const [id, key, output] of [['setStart','start','timeStart'], ['setEnd','end','timeEnd']]) {
    $(id).onclick = () => {
      if (!timing || !frameReady()) return
      until = null
      media.player.pause()
      timing[key] = now()
      $(output).textContent = book.clock(timing[key])
      say('已选当前画面。点「应用」保存这次调整。')
    }
  }
  $('previewTime').onclick = () => {
    if (timing && validRange(timing)) replay(timing)
  }
  $('cancelTime').onclick = () => {
    if (!timing) return
    media.player.pause()
    timing = until = null
    progress()
    say('已取消调整，原记录不变。')
  }
  $('applyTime').onclick = () => {
    if (!timing || !validRange(timing)) return
    const copy = timing
    const {id, start, end, choice, note} = copy
    media.player.pause()
    timing = null
    const entry = {start, end, choice, note}
    if (copy.server) entry.server = copy.server
    if (!change({type:'edit', id, entry})) timing = copy
    else say('起止时间已更新，判定未改。可点「撤销」恢复。')
  }
  function replay(row) {
    if (!media || busy || selecting || !row) return
    const {player} = media
    until = row.end
    player.currentTime = row.start / 1000
    player.play().catch(() => {
      if (media?.player === player && until === row.end) say('已定位，请按播放键。')
    })
  }
  function setResult(message) {
    $('fullResult').textContent = message
    $('fullResult').hidden = !message
  }

  function forgetOpening() {
    openingScan = null
    $('openingHint').replaceChildren()
  }
  function clearSearch() {
    stopScan()
    forgetOpening()
    setResult('')
    walks = []
    repeats = []
    showWalks(project())
    more = false
    area = selecting = null
    RallyFrame.close()
  }
  $('moreScan').onclick = () => { more = !more; progress() }
  function setBegin(clear) {
    if (!more || scanning || review || timing || mark !== null || !frameReady()) return
    const start = clear ? (draft.base.previousEnd ?? 0) : now()
    if (clear && !project().begin) return
    if (!clear && (!start || start >= media.end)) {
      return say('请把进度条拖到第一球之前。默认从片头开始。', true)
    }
    media.player.pause()
    if (change({type:'begin',start})) {
      say(start ? '本局从 ' + boundary(start) + ' 开始。点「' + scanLabel(project()) + '」，原记录保留。'
        : '已恢复从片头开始。可重新整段找球，原记录保留。')
    }
  }
  $('startGame').onclick = () => setBegin(false)
  $('clearStart').onclick = () => setBegin(true)
  function setLimit(clear) {
    if (!more || scanning || review || timing || mark !== null || !frameReady()) return
    const v = project()
    if (v.finish != null || (clear && v.limit == null)) return
    media.player.pause()
    const end = clear ? null : now()
    if (change({type:'limit',end})) {
      say((clear ? '已取消本局终点。' : '本局终点 ' + boundary(end) + '。') +
        '点「' + scanLabel(project()) + '」，原记录保留。')
    }
  }
  $('limitGame').onclick = () => setLimit(false)
  $('clearLimit').onclick = () => setLimit(true)
  $('selectCourt').onclick = () => {
    if (review || timing || scanning || !frameReady()) return
    until = null
    const v = media.player
    RallyFrame.open(v,'拖动框选本场',
      b => b.w >= v.videoWidth / 8 && b.h >= v.videoHeight / 8,
      valid => { $('applyCourt').disabled = !valid }, area)
    selecting = {time:v.currentTime}
    progress()
    say('框内会保留双方的动作。拖错了可以重新画。')
  }
  $('cancelCourt').onclick = () => {
    if (!selecting) return
    selecting = null
    RallyFrame.close()
    progress()
    say(area ? '已取消，仍按原场地查找。' : '已取消，仍按全画面查找。')
  }
  $('applyCourt').onclick = () => {
    const box = RallyFrame.box()
    if (!selecting || !box) return
    const v = media.player
    if (!v.paused || v.seeking || v.currentTime !== selecting.time ||
        v.videoWidth !== box.width || v.videoHeight !== box.height) {
      return say('画面已变化，请取消后重新框选。', true)
    }
    let next
    try { next = RallyMotion.court(v,box) }
    catch { return say('无法读取场地，请取消后重试。', true) }
    clearSearch()
    area = next
    progress()
    say('已选场地。点「整段找球并核分」，只找框内的动作。')
  }
  $('clearCourt').onclick = () => {
    if (scanning || selecting || busy || timing || review) return
    clearSearch()
    progress()
    say('已恢复全画面查找，记分不变。')
  }
  function changedView(error,end) {
    return stamp(error.time) + ' 附近画面变化较大，至 ' + stamp(end) +
      ' 尚未查完。本次结果已丢弃，记分保留。请清除选框后再查，或手动标记。'
  }

  function unreviewedWalks(rows, v = project()) {
    if (!walks.length) return []
    const end = gameEnd(v)
    return RallyMotion.reviewQueue(fromStart(walks,v.begin),rows).filter(part=>part.walk && inGame(part,end))
  }

  $('walkList').ontoggle = () => {
    if ($('walkList').open && !$('walkList').hidden) $('walkList').scrollIntoView({block:'nearest'})
  }

  // Use the existing scan ranges, including after a save and reopen. The
  // report can play an interval but cannot submit it to the scoring queue.
  function showGaps(gaps) {
    const list=$('gapList'), rows=$('gapRows')
    rows.replaceChildren()
    list.hidden=!media || !!review || !gaps.length
    if (list.hidden) {
      list.open=false
      return
    }
    list.querySelector('summary').textContent='回看未核片段 · ' + gaps.length + ' 段'
    const pageSize=12
    const available=button=>rows.contains(button) && list.open && !list.hidden &&
      !list.inert && media && mark===null && !scanning && !review && !selecting && !timing && !busy
    function page(first) {
      rows.replaceChildren()
      for (const gap of gaps.slice(first,first+pageSize)) {
        const play=element('button',(gap.rest?'▶ 空档 ':'▶ ') + boundary(gap.start) + ' – ' + boundary(gap.end))
        play.onclick=()=>{
          if (!available(play)) return
          replay(gap)
          $('screen').scrollIntoView({block:'nearest'})
        }
        rows.append(play)
      }
      if (gaps.length>pageSize) {
        for (const [label,offset] of [['上一页',-pageSize],['下一页',pageSize]]) {
          const next=element('button',label)
          const target=first+offset
          next.disabled=target<0 || target>=gaps.length
          next.onclick=()=>{
            if (next.disabled || !available(next)) return
            page(target)
            rows.firstElementChild.focus()
          }
          rows.append(next)
        }
      }
    }
    page(0)
  }

  function showWalks(v) {
    const list = $('walkList'), rows = $('walkRows')
    const gaps = unreviewedWalks(v.rows,v)
    list.hidden = !!review || !gaps.length
    if (!gaps.length) list.open = false
    list.querySelector('summary').textContent = '疑似走动 ' + gaps.length + ' 段 · 查看'
    rows.replaceChildren()
    for (const {start,end} of gaps) {
      const item = element('div','')
      item.className = 'clip'
      const play = element('button','▶ ' + stamp(start) + ' – ' + stamp(end))
      const add = element('button','补为待确认')
      add.className = 'accept'
      const available = () => rows.contains(item) && !list.inert && !list.hidden && list.open
      play.onclick = () => {
        if (!available()) return
        replay({start,end})
        $('screen').scrollIntoView({block:'nearest'})
      }
      add.onclick = () => {
        if (!available() || !frameReady()) return
        media.player.pause()
        recordPoint({start,end,choice:'pending',note:'运动片段'})
      }
      item.append(play,add)
      rows.append(item)
    }
  }

  function stopScan() {
    scanning?.abort()
    scanning = null
    searchingAll = false
    $('fullScan').textContent = '整段找球并核分'
    $('scan').textContent = '自动找片段'
    $('clips').replaceChildren()
    $('clips').hidden = true
  }
  $('fullScan').onclick = async () => {
    if (!media || busy || selecting || review || timing || mark !== null) return
    if (searchingAll) {
      setResult($('fullResult').textContent.replace('正在查找', '已取消'))
      stopScan()
      progress()
      say('查找已取消，手录不变。')
      return
    }
    if (scanning) return
    stopScan()
    forgetOpening()
    // Leave earlier gaps available if a rescan is interrupted. Rebuild
    // controls so an old click cannot act on the next scan.
    showGaps(missing(project()))
    showWalks(project())
    const job = new AbortController()
    const item = media
    const v = project(), startMs = v.begin
    const end = gameEnd(v)
    const limit = end ?? item.end
    scanning = job
    searchingAll = true
    until = null
    item.player.pause()
    progress()
    say(v.limit != null ? '正在查找选定的本局范围，找到的片段需逐球确认。'
      : startMs ? '正在从本局起点查找，找到的片段需逐球确认。'
      : '正在查找整段录像，找到的片段需逐球确认。请一次只复盘一局。')
    const onProgress = fraction => {
      if (scanning !== job) return
      $('fullScan').textContent = '取消查找 ' + Math.floor(fraction * 100) + '%'
      setResult('正在查找，尚未检查 ' + stamp(startMs + Math.round(fraction * (limit - startMs))) + ' – ' + stamp(limit) + '。')
    }
    try {
      const found = await RallyMotion.scanAll(item.url, {signal:job.signal, startMs, endMs:limit, onProgress, area})
      if (scanning !== job || media !== item) return
      // Stored scanRanges contain times only. Keep the live motion evidence
      // separately, and only if this scan reached the end of this recording.
      if (limit === item.end) openingScan = {found,startMs}
      const available = RallyMotion.reviewQueue(found, project().rows).filter(row=>inGame(row,end))
      repeats = found.filter(part=>part.repeatOf)
      const queue = available.filter(part=>!part.walk).map(withReference)
      walks = available.filter(part=>part.walk)
      // Save this scan even where a decision currently hides the suggestion.
      // Keep automatic joins as one span, without recording pending ledger rows.
      const offered = new Map(queue.filter(row=>!row.id).map(row=>[row.start,row.end]))
      candidates = []
      for (const part of found) {
        if (part.walk || part.start < (candidates.at(-1)?.end ?? 0)) continue
        candidates.push({start:part.start,end:offered.get(part.start) ?? part.end})
      }
      // Only a different set of saved times needs another download to continue.
      if (savedScan?.length === candidates.length &&
          candidates.every((r,i)=>r.start === savedScan[i].start && r.end === savedScan[i].end)) {
        savedScan = candidates
      }
      requested = null
      render()
      if (!queue.length) {
        const leftovers = missing(project()).filter(r=>r.rest).length
        const notes = []
        if (leftovers) notes.push('长段空档 ' + leftovers + ' 段')
        if (walks.length) notes.push('疑似走动 ' + walks.length + ' 段')
        setResult((area ? '仅找框内 · ' : '') +
          (end === null ? '已查到片尾，' : (v.limit != null ? '已查到 ' : '已查到局末 ') + boundary(end) + '，') + (notes.length
          ? '仅找到' + notes.join('、') + '。请在本局报告中查看。'
          : '没有新的待核片段。' + (end === null ? '可继续手动标记。' : '后段不计入本局。')))
        say($('fullResult').textContent)
        if (notes.length) $(leftovers ? 'gapList' : 'walkList').scrollIntoView({block:'nearest'})
        return
      }
      setResult('')
      review = {queue, index:0, confirmed:0, full:true}
      reviewNext()
    } catch (e) {
      if (scanning === job) {
        setResult(e.name === 'CourtChanged' ? changedView(e,limit) : '查找中断，未检查完录像。已记结果保留。')
        say($('fullResult').textContent, true)
      }
    } finally {
      if (scanning === job) { stopScan(); progress() }
    }
  }

  async function scan(startMs = 0, previousWindow = null) {
    if (busy || timing || review || selecting || !media) return
    if (scanning) { stopScan(); progress(); say('已取消，记录不变。'); return }
    const v = project()
    startMs = Math.max(v.begin,startMs)
    const limit = gameEnd(v) ?? media.end
    if (startMs >= limit) return say('已到局末或录像末尾，请往前定位后再找。', true)
    const endMs = Math.min(limit, startMs + 600000)
    const span = stamp(startMs) + ' – ' + stamp(endMs)
    stopScan()
    forgetOpening()
    const job = new AbortController()
    scanning = job
    // "Continue" stays with the previous results even when tools are closed.
    more = true
    progress()
    const onProgress = x => {
      if (scanning === job) $('scan').textContent = '取消扫描 ' + Math.round(x * 100) + '%'
    }
    onProgress(0)
    say('正在查找 ' + span + ' 的运动片段。可继续看球，扫描不记分。')
    try {
      const {rows:found, tail, preceding, joined} = await RallyMotion.scanWindow(media.url,
        {signal:job.signal, onProgress, startMs, endMs, previousWindow, area})
      if (scanning !== job) return
      if (found.some(row => row.start < startMs || row.end > endMs || row.start >= row.end)) {
        throw new Error('片段超出扫描范围。')
      }
      const clips = $('clips')
      clips.hidden = false
      clips.append(element('p', span + (found.length
        ? '　点击时间回看，确认是这一球再补入。切镜可能入选，短球可能遗漏。'
        : '　未找到明显运动，仍可以手动标记。')))
      // Validate each window before using its results. Only the adjacent
      // scan can supply a preceding row. Never extend an existing decision.
      const play = (button, range) => {
        if (clips.contains(button) && !timing && !review) replay(range)
      }
      if (preceding && !joined) {
        const previous = element('button', '▶ 回看上段 ' + stamp(preceding.start) + ' – ' + stamp(preceding.end))
        previous.onclick = () => play(previous, preceding)
        clips.append(previous)
      }
      for (const part of found) {
        const across = joined && part === found[0]
        const row = across ? {start:preceding.start, end:part.end} : part
        const pair = document.createElement('div')
        pair.className = 'clip'
        const warning = row.end - row.start > 30000 ? ' · 可能含多球' : ''
        const label = across ? '▶ 跨段回看 ' : '▶ '
        const go = element('button', label + stamp(row.start) + ' – ' + stamp(row.end) + warning)
        go.onclick = () => play(go, row)
        const accept = element('button', '补为待确认')
        accept.className = 'accept'
        accept.onclick = () => {
          if (!clips.contains(accept) || timing || review || !frameReady()) return
          media.player.pause()
          recordPoint({...row, choice:'pending', note:'运动片段'})
        }
        pair.append(go, accept)
        clips.append(pair)
      }
      if (endMs < limit) {
        const next = element('button', '接着找 →')
        next.id = 'scanNext'
        next.onclick = () => { if (clips.contains(next)) scan(endMs, tail) }
        clips.append(next)
      }
      say('扫描完成。请按实际画面确认每一球，片段不会自动记分。')
    } catch (e) {
      if (scanning === job) say(e.name === 'CourtChanged' ? changedView(e,endMs) :
        '未能读取画面变化，可继续手动记分。', true)
    } finally {
      if (scanning === job) {
        scanning = null
        $('scan').textContent = '自动找片段'
        progress()
      }
    }
  }

  // Keep paths and names out of the draft. Sample matching is a guard against
  // accidental selection, not a guarantee that every frame is identical.
  async function key(file) {
    const n = 128 * 1024
    const chunks = [String(file.size) + '/']
    for (const fraction of [0, .25, .5, .75, 1]) {
      const start = Math.floor(Math.max(0, file.size - n) * fraction)
      chunks.push(file.slice(start, start + n))
    }
    const sha = await crypto.subtle.digest('SHA-256', await new Blob(chunks).arrayBuffer())
    return '简版-' + [...new Uint8Array(sha)].slice(0, 20).map(x => x.toString(16).padStart(2, '0')).join('')
  }

  function dispose(item) {
    if (!item) return
    clearTimeout(item.timer)
    item.player.pause()
    item.player.removeAttribute('src')
    item.player.load()
    item.player.remove()
    URL.revokeObjectURL(item.url)
  }

  function detach() {
    clearSearch()
    RallyScore.reset()
    const old = media
    media = mark = until = timing = review = null
    clearTimeout(pointGuard)
    pointGuard = null
    dispose(old)
  }

  function playable(player, url) {
    return new Promise((resolve, reject) => {
      const timer = setTimeout(bad, 15000)
      function finish() {
        clearTimeout(timer)
        player.onloadeddata = player.onerror = null
      }
      function bad() {
        finish()
        reject(new Error('没有读到可播放的画面。请试用 MP4，或用「转换不兼容录像.cmd」另存兼容副本。'))
      }
      player.onerror = bad
      player.onloadeddata = () => {
        if (!player.videoWidth || !player.videoHeight || !(player.duration > 0 && player.duration < 360000)) return bad()
        finish()
        resolve()
      }
      player.src = url
    })
  }

  // The standalone HTML has no native file bridge. Only the embedded page
  // sends the File the user selected. No path or executable comes from JS.
  const host = globalThis.location?.origin === 'https://lite.invalid' && globalThis.chrome?.webview
  if (host) {
    globalThis.rallyDirty = dirty
    $('help').querySelector('p').textContent = '无法播放或跳转时会自动在本机制作兼容预览。重开进度时仍请选择原录像。'
  }
  function nativeFile(file, title, convert) {
    const id = crypto.randomUUID().replaceAll('-', '')
    const cancel = $('cancelPreview')
    let stopped = false, cleanup = () => {}
    if (convert) {
      cancel.hidden = false
      cancel.disabled = false
      say('正在本机准备兼容预览，原录像保持不变。')
    }
    return new Promise((resolve, reject) => {
      const fail = () => reject(new Error(stopped ? '预览已取消，可以重新选片。' :
        '无法制作兼容预览。请检查录像是否完整、在本机磁盘上且剩余空间充足。'))
      function receive(event) {
        if (typeof event.data !== 'string') return
        const [kind, request, raw] = event.data.split('/')
        if (request !== id) return
        const amount = Number(raw)
        if (kind === 'progress') {
          if (convert && !stopped) say('正在制作兼容预览　' + amount + '%')
          return
        }
        if (!stopped && !convert && ['length', 'align'].includes(kind) && amount >= 0 && amount < 360000000) {
          return resolve({end: amount, align: kind === 'align'})
        }
        if (stopped || !(amount > 0 && amount < 360000000)) return fail()
        const handle = event.additionalObjects?.[0]
        if (kind !== 'ready' || !convert || handle?.kind !== 'file') return fail()
        handle.getFile().then(result => stopped ? fail() : resolve({file: result, end: amount}), fail)
      }
      const finish = () => {
        host.removeEventListener('message', receive)
        clearTimeout(timeout)
        cancel.hidden = true
        cancel.onclick = null
      }
      const timeout = setTimeout(() => {
        host.postMessage('cancel/' + id)
        fail()
      }, convert ? 12 * 3600000 : 30000)
      cleanup = finish
      cancel.onclick = () => {
        stopped = cancel.disabled = true
        say('正在停止转换…')
        host.postMessage('cancel/' + id)
      }
      host.addEventListener('message', receive)
      try {
        host.postMessageWithAdditionalObjects((convert ? 'convert/' : 'measure/') + id + '/' + title.slice(-40), [file])
      } catch { fail() }
    }).finally(() => cleanup())
  }

  async function prepare(file, title, converted, measured) {
    const source = converted ? await nativeFile(file, title, true) : {file}
    const player = document.createElement('video')
    player.controls = true
    player.preload = 'auto'
    player.playsInline = true
    player.disableRemotePlayback = true
    player.setAttribute('aria-label', '比赛录像')
    const next = {player, url: URL.createObjectURL(source.file), name: file.name, file, title, converted}
    try {
      await playable(player, next.url)
      if (!converted && measured) source.end = measured.end
      next.end = Math.floor(player.duration * 1000)
      if (source.end) next.end = Math.min(next.end, source.end)
      if (player.error) throw new Error('录像读取中断。')
      return next
    } catch (e) {
      dispose(next)
      if (!converted && host) return prepare(file, title, true)
      throw e
    }
  }

  async function recover(item) {
    if (media !== item || item.recovering) return
    // A draft may be awaiting File.text(). Keep its original binding until
    // validation completes. Never allow two owners of the busy flag.
    if (busy) { item.deferred = true; return }
    if (!host || item.converted) {
      detach()
      render()
      say('录像读取中断，进度仍保留。请保存进度后重新选片。', true)
      return
    }
    item.recovering = true
    const target = item.target ?? item.player.currentTime
    const rate = item.player.playbackRate
    const start = mark
    const title = draft.base.title
    detach()
    busy = true
    render()
    try {
      const next = await prepare(item.file, title, true)
      attach(next)
      next.player.playbackRate = rate
      $('rate').value = String(rate)
      if (start !== null && start < next.end) mark = start
      next.player.currentTime = Math.min(target, next.end / 1000)
      say('已切到兼容预览，原来的记录和起点已保留。请核对位置后继续。')
    } catch (e) {
      say(e.message + ' 本局记录仍在。', true)
    } finally { busy = false; render() }
  }

  function attach(next) {
    const {player} = next
    if (!draft || next.title !== draft.base.title) {
      dispose(next)
      throw new Error('录像与进度不匹配，已停止切换。')
    }
    const v = project()
    if (!fitsVideo(v, next.end, candidates.at(-1)?.end)) {
      dispose(next)
      throw new Error('画面短于已有记录，进度未改动，请核对录像。')
    }
    media = next
    $('help').open = false
    $('screen').append(player)
    $('rate').value = '1'
    function watchSeek() {
      if (media !== next) return
      clearTimeout(next.timer)
      next.target = player.currentTime
      next.timer = setTimeout(() => {
        if (player.seeking || player.readyState < 2) recover(next)
      }, 10000)
    }
    if (host) {
      player.onseeking = watchSeek
      player.onseeked = () => {
        if (player.readyState < 2) return
        clearTimeout(next.timer)
        next.target = null
      }
    }
    player.ontimeupdate = () => {
      if (media !== next || player.seeking || (until === null && !host)) return
      const edge = until ?? next.end
      if (now() >= edge && (until !== null || !player.paused)) {
        until = null
        player.pause()
        if (player.currentTime > edge / 1000) player.currentTime = edge / 1000
      }
    }
    player.onerror = () => recover(next)
  }

  async function openVideo(file) {
    if (media) throw new Error('换片前请保存本局，再点「新一局」。')
    if (!file.size) throw new Error('这份录像是空的。')
    const raw = await key(file)
    if (draft && draft.base.title.slice(-40) !== raw.slice(-40)) {
      throw new Error('这段录像与进度不匹配，请选择当时使用的同一份文件。')
    }
    if (host) say('正在打开录像…')
    const source = host ? await nativeFile(file, raw, false) : null
    const title = source?.align ? '对齐-' + raw.slice(-40) : raw
    if (draft && draft.base.title !== title) {
      throw new Error('原录像的首帧有偏移，不能混用两种时间轴。请回到保存进度时用的版本。')
    }
    const next = await prepare(file, title, !!source && (source.align || !source.end), source)
    if (!draft) {
      saved = draft = book.create({...config, title})
      savedScan = candidates
    }
    attach(next)
    resume()
    if (next.converted) say('兼容预览已就绪。下次继续复盘时，仍请选择原录像。')
  }

  function resume() {
    const v = project(), tail = v.rows.at(-1)
    if (media && (tail || v.begin)) media.player.currentTime = (tail?.end ?? v.begin) / 1000
    say(!media ? '进度已恢复。请再选原录像，进度中没有视频。'
      : tail ? '已定位到最后一条记录。录像抽样匹配，请核对画面。'
      : v.begin || v.limit != null ? '已定位到本局起点。点「' + scanLabel(v) + '」。'
      : '点「整段找球并核分」依次看球，也可以直接播放，看到一球结束就点得分方。')
  }
  function leave() {
    if (!dirty()) return true
    return confirm(draft === saved ? '查找结果尚未保存。放弃这次查找的时间吗？' : '当前记录尚未保存。放弃这些改动吗？')
  }
  async function restore(file) {
    if (!file.size || file.size > 2097152) throw new Error('请选择简版下载的进度文件。')
    const {scanRanges = [], ...loaded} = await book.unpack(await file.text())
    const v = book.project(loaded)
    if (!host && loaded.base.title.startsWith('对齐-')) {
      throw new Error('这份进度使用了首帧对齐，请用「启动羽迹.cmd」继续复盘。')
    }
    if (!/^(简版|对齐)-[0-9a-f]{40}$/.test(loaded.base.title) ||
        JSON.stringify(loaded.base.initial) !== '[0,0]' || loaded.base.target !== 21 ||
        loaded.ops.some(o => !['add','insert','edit','split','begin','finish','limit','undo','redo'].includes(o.action.type) ||
          (o.action.entry && (!Object.hasOwn(types, o.action.entry.choice) || o.action.entry.start === null)))) {
      throw new Error('请选择由羽迹简版保存的单局进度。')
    }
    if (media && loaded.base.title.slice(-40) === draft.base.title.slice(-40) && loaded.base.title !== draft.base.title) {
      throw new Error('进度和本次录像使用不同的起点，请回到保存进度时用的版本。')
    }
    if (media && (loaded.base.title !== draft.base.title || !fitsVideo(v, media.end, scanRanges.at(-1)?.[1]))) {
      throw new Error('这份进度与录像不匹配。本局未更改，请先保存并开启新一局。')
    }
    if (!leave()) return
    clearSearch()
    media?.player.pause()
    mark = until = null
    requested = null
    setResult('')
    candidates = scanRanges.map(([start,end])=>({start,end}))
    savedScan = candidates
    saved = draft = Object.freeze(loaded)
    hasProgressFile = true
    resume()
  }

  async function open(file, isBook) {
    if (!file || busy) return
    if (selecting) return say('请先应用或取消场地框选。', true)
    if (searchingAll) return say('请先取消整段查找。', true)
    if (review) return say('请先退出核分。', true)
    if (timing) return say('请先应用或取消本次时间调整。', true)
    busy = true
    progress()
    media?.player.pause()
    try {
      if (isBook) await restore(file)
      else await openVideo(file)
    } catch (e) {
      say(e.name === 'Error' ? e.message : '读取失败，请检查文件仍在本机且可以访问。', true)
      if (!isBook && !media) $('help').open = true
    } finally {
      busy = false
      if (media?.deferred) await recover(media)
      else render()
    }
  }

  function download(data, name, type) {
    const a = document.createElement('a')
    const url = URL.createObjectURL(new Blob([data], {type}))
    a.href = url
    a.download = name
    document.body.append(a)
    a.click()
    a.remove()
    setTimeout(() => URL.revokeObjectURL(url), 60000)
  }
  async function saveProgress(advance = null) {
    const copy = draft, scan = candidates
    const job = {copy,scan,advance}
    saving = job
    requested = null
    progress()
    try {
      const scanRanges = scan.map(row=>[row.start,row.end])
      const data = await book.pack(scanRanges.length ? {...copy,scanRanges} : copy)
      if (saving !== job || copy !== draft || scan !== candidates) return
      download(data, '羽迹进度-' + copy.id.slice(0, 6) + '-' + copy.ops.length + '.json', 'application/json')
      requested = job
      say('已请求下载进度。请检查下载目录，确认 JSON 已保存。若取消或失败，可重新保存。')
    } catch (e) { say(e.message, true) }
    finally {
      if (saving === job) {
        saving = null
        progress()
        if (advance && requested === job) $('confirmSave').scrollIntoView({block:'center'})
      }
    }
  }
  $('save').onclick = () => saveProgress()
  function offerOpening(row) {
    const box = $('openingHint')
    const owner = draft
    const preview = element('button','回看首球')
    const accept = element('button','用此起点')
    const dismiss = element('button','忽略')
    preview.id = 'previewOpening'
    accept.id = 'acceptOpening'
    accept.className = 'green'
    dismiss.id = 'dismissOpening'
    const active = () => draft === owner && media && canSwitch() && !box.hidden && box.contains(accept)
    preview.onclick = () => { if (active()) replay(row) }
    accept.onclick = () => {
      if (!active()) return
      media.player.pause()
      if (!change({type:'begin',start:row.start})) return
      media.player.currentTime = row.start/1000
      say('已设置本局起点，尚未判分。可以撤销，或在「更多」中调整。')
      $('fullScan').focus()
    }
    dismiss.onclick = () => {
      if (!active()) return
      box.replaceChildren()
      progress()
      $('fullScan').focus()
    }
    box.replaceChildren(element('strong','首球可能在 ' + boundary(row.start)),preview,accept,dismiss)
  }
  function nextGame() {
    const start = nextStart(project())
    if (start === null || !canSwitch() || saving?.copy === draft) return
    if (needsSave()) return saveProgress(media)
    let next
    try {
      next = book.create({...config, title:draft.base.title, previousEnd:start})
      media.player.pause()
      media.player.currentTime = start / 1000
    } catch {
      say('未能开始下一局。本局仍在，请检查录像后重试。', true)
      return
    }
    const court = area
    const opening = openingScan && openingScan.startMs <= start
      ? RallyMotion.openingAfter(openingScan.found,start) : null
    clearSearch()
    area = court
    RallyScore.reset()
    until = null
    candidates = []
    savedScan = saved = requested = null
    hasProgressFile = false
    draft = next
    if (opening) offerOpening(opening)
    $('gapList').open = $('walkList').open = false
    render()
    say('上一局已单独保存。新一局从 ' + boundary(start) + ' 开始，可直接找球或在「更多」中调整起点。')
    $('fullScan').focus()
  }
  $('nextGame').onclick = nextGame
  $('confirmSave').onclick = () => {
    if (!requested || requested.copy !== draft || requested.scan !== candidates ||
        busy || $('confirmSave').hidden || $('confirmSave').disabled) return
    const advance = requested.advance && requested.advance === media
    saved = draft
    savedScan = candidates
    hasProgressFile = true
    requested = null
    progress()
    if (advance) return nextGame()
    say('下次点「打开进度」选择 JSON，再选同一份录像。')
  }
  $('export').onclick = () => {
    const v = project()
    const report = analyze(v)
    const lines = ['羽迹 · 本局报告', '我方 ' + v.points[0] + ' ∶ ' + v.points[1] + ' 对方', report.total,
      ...($('fullResult').hidden ? [] : [$('fullResult').textContent]),
      ...report.gaps.map(g=>(g.rest?'长段空档，未核对　':'未核片段　') + book.clock(g.start) + ' – ' + book.clock(g.end)),
      ...unreviewedWalks(v.rows).map(g=>'疑似走动，未核对　' + book.clock(g.start) + ' – ' + book.clock(g.end)),
      ...(v.pending ? ['比分暂记，尚有 ' + v.pending + ' 球待确认。'] : []),
      '本局手动记录，待确认不计分。快捷回看最多取前 8 秒，并非完整回合时长。',
      ...report.metrics.map(m => m.join('　')), report.message, '', '逐球记录']
    for (const [i, r] of v.rows.entries()) {
      lines.push([i + 1, book.clock(r.start) + ' – ' + book.clock(r.end),
        r.choice === 'let' ? '重发 · ' + servers[r.server || ''] : types[r.choice], r.score.join('∶'), r.note].join('　'))
    }
    download('\uFEFF' + lines.join('\r\n'), '羽迹报告-' + draft.id.slice(0, 6) + '.txt', 'text/plain;charset=utf-8')
  }

  $('restore').onclick = () => $('bookFile').click()
  $('pick').onclick = () => $('videoFile').click()
  for (const id of ['videoFile', 'bookFile']) $(id).onchange = e => {
    const file = e.target.files[0]
    e.target.value = ''
    open(file, id === 'bookFile')
  }
  window.ondragover = e => { e.preventDefault(); document.body.classList.add('drag') }
  window.ondragleave = () => document.body.classList.remove('drag')
  window.ondrop = e => {
    e.preventDefault()
    document.body.classList.remove('drag')
    const files = e.dataTransfer.files
    if (files.length !== 1) return say('一次请只拖入一个文件。', true)
    open(files[0], /\.json$/i.test(files[0].name))
  }
  $('reset').onclick = () => {
    if (!leave()) return
    detach()
    candidates = []
    draft = saved = requested = savedScan = null
    hasProgressFile = false
    $('help').open = false
    render()
    say('请选择下一局录像，或打开一份已保存的进度。')
  }
  $('scan').onclick = () => scan()
  $('scanHere').onclick = () => { if (frameReady()) scan(now()) }
  $('rate').onchange = e => { media.player.playbackRate = Number(e.target.value) }
  for (const [id, delta] of [['back', -5], ['forward', 5]]) $(id).onclick = () => {
    until = null
    media.player.currentTime = Math.max(0, Math.min(media.end / 1000, media.player.currentTime + delta))
  }
  $('mark').onclick = () => {
    if (review) return confirmPoint('replay')
    if (!frameReady()) return
    const time = now()
    if (mark === null) {
      const v = project()
      if (v.limit != null && time >= v.limit) return say('已到本局终点，请往前定位。', true)
      if (time < v.begin) return say('早于本局起点，可在「更多」中调整。', true)
      const index = v.rows.findIndex(r => time >= r.start && time < r.end)
      if (index >= 0) return say('起点与第 ' + (index + 1) + ' 条记录重叠，请选空档或调整原记录。', true)
      if (time >= media.end) return say('已到录像末尾，请往前定位。', true)
    }
    mark = mark === null ? time : null
    until = null
    progress()
    say(mark === null ? '已取消起点。' : '起点已记下。播放到这球结束，点得分方或待确认。')
  }
  for (const choice of ['A', 'B', 'pending']) $(choice).onclick = () => point(choice)
  $('let').onclick = () => { if (!$('let').disabled) point('let') }
  for (const type of ['undo', 'redo']) $(type).onclick = () => change({type})
  window.addEventListener('beforeunload', e => {
    if (dirty()) { e.preventDefault(); e.returnValue = true }
  })
  render()
})()

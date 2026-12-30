'use strict'
;(() => {
  const $ = id => document.getElementById(id)
  const book = globalThis.RallyBook
  const types = {A: '我方得分', B: '对方得分', pending: '待确认', replay: '不计分'}
  const config = {initial: [0, 0], target: 21, mode: 'unknown', game: null}
  let draft = null, media = null, mark = null, until = null, scanning = null
  let saved = null, requested = null, busy = false
  const project = () => draft ? book.project(draft) : {rows: [], points: [0, 0]}
  const dirty = () => draft !== saved
  const now = () => Math.floor(media.player.currentTime * 1000)
  const stamp = t => book.clock(t).split('.')[0].replace(/^0:/, '')
  const length = t => (t / 1000).toFixed(1) + ' 秒'
  const active = v => v.rows.filter(x => x.choice !== 'replay')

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
    const ready = !!media && !busy
    for (const id of ['back', 'forward', 'rate', 'scan', 'mark', 'A', 'B', 'pending']) {
      $(id).disabled = !ready
    }
    for (const id of ['reset', 'pick', 'restore']) $(id).disabled = busy
    $('save').disabled = $('export').disabled = busy || !draft
    $('undo').disabled = busy || !v.canUndo
    $('redo').disabled = busy || !v.canRedo
    $('highlight').disabled = !ready
    const checking = dirty() && draft === requested && !busy
    $('confirmSave').hidden = !checking
    $('state').hidden = checking
    $('reset').hidden = !draft
    $('state').textContent = busy ? '正在处理…' : dirty() ? '进度未保存' : draft ? '本机复盘' : '仅在本机处理'
    $('state').classList.toggle('dirty', dirty())
    $('mark').textContent = mark === null ? '标记起点' : '取消起点'
    $('spanTime').textContent = mark === null ? '默认回看最近 8 秒' : '从 ' + stamp(mark) + ' 开始'
    $('rows').inert = $('clips').inert = busy
  }

  function analyze(v) {
    const [a, b] = v.points
    const streak = {A: 0, B: 0}
    let prev, n = 0, loss = null, longest = null
    for (const r of v.rows) {
      if (r.choice === 'replay') continue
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
    if (v.pending) message += ' 待确认的 ' + v.pending + ' 球暂不计分，连分分开计算。'
    if (v.terminal) message += v.after ? ' 已超过 21 分制的局末，请检查是否混入下一局。' : ' 按已记分数已到局末。'
    return {metrics, message, focus: loss || longest}
  }

  function render() {
    const v = project()
    progress(v)
    $('empty').hidden = !!media
    $('prompt').textContent = draft && !media ? '再选原录像，继续回看' : '拖入一段比赛录像'
    $('filename').textContent = media ? media.name : draft ? '已打开进度' : '开始一局复盘'
    $('home').textContent = v.points[0]
    $('away').textContent = v.points[1]
    $('count').textContent = '已记 ' + active(v).length + ' 球'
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
      const play = element('button', '▶ ' + stamp(row.start))
      play.disabled = !media
      play.title = '回看 ' + length(row.end - row.start)
      play.onclick = () => replay(row)
      const edit = document.createElement('select')
      edit.setAttribute('aria-label', '第 ' + pos + ' 条记录的结果')
      for (const [code, label] of Object.entries(types)) edit.add(new Option(label, code))
      edit.value = row.choice
      edit.onchange = () => {
        const {start, end, note} = row
        if (!change({type: 'edit', id: row.id, entry: {choice: edit.value, start, end, note}})) {
          edit.value = row.choice
        }
      }
      line.append(element('small', '#' + pos), play, edit, element('b', row.score.join('∶')))
      rows.append(line)
    })
    rows.scrollTop = top
    const report = analyze(v)
    $('metrics').replaceChildren(...report.metrics.map(([label, value]) => {
      const item = element('div', label)
      item.append(element('b', value))
      return item
    }))
    $('insight').textContent = report.message
    $('highlight').hidden = !report.focus || !media
    $('highlight').onclick = () => replay(report.focus)
  }

  function change(action) {
    if (busy || !draft) return false
    try {
      draft = book.apply(draft, draft.ops.length, action)
      requested = null
      mark = until = null
      render()
      if (action.type === 'add') $('rows').scrollTop = 0
      say(action.type === 'add' ? '已记下。按播放继续，或在逐球回看里改判。' : '已按最新记录更新比分和报告。')
      return true
    } catch (e) { say(e.message, true); return false }
  }

  function point(choice) {
    if (!media || busy) return
    media.player.pause()
    const end = now()
    const last = project().rows.at(-1)?.end || 0
    if (end <= last || (mark !== null && mark < last)) {
      return say('请播放到上一条记录之后再记下一球。已记的球可以直接改判。', true)
    }
    const start = mark ?? Math.max(last, end - 8000)
    if (start >= end) return say('请播放到这球结束再记分。', true)
    change({type: 'add', entry: {choice, start, end, note: mark === null ? '快捷回看' : '已标起点'}})
  }
  function replay(row) {
    if (!media || busy || !row) return
    const {player} = media
    until = row.end
    player.currentTime = row.start / 1000
    player.play().catch(() => {
      if (media?.player === player && until === row.end) say('已定位，请按播放键。')
    })
  }
  function stopScan() {
    scanning?.abort()
    scanning = null
    $('scan').textContent = '自动找片段'
    $('clips').replaceChildren()
    $('clips').hidden = true
  }
  async function scan() {
    if (busy || !media) return
    if (scanning) { stopScan(); say('已取消，记录不变。'); return }
    stopScan()
    const job = new AbortController()
    scanning = job
    const onProgress = x => {
      if (scanning === job) $('scan').textContent = '取消扫描 ' + Math.round(x * 100) + '%'
    }
    onProgress(0)
    say('正在抽看前 10 分钟的画面变化。可继续看球，扫描不记分。')
    try {
      const found = await RallyMotion.scan(media.url, {signal: job.signal, onProgress})
      if (scanning !== job) return
      const clips = $('clips')
      clips.hidden = false
      clips.append(element('p', found.length
        ? '前 10 分钟内的运动片段，点击回看。切镜也可能入选，短动作可能遗漏。'
        : '前 10 分钟未找到明显运动，仍可以手动标记。'))
      for (const row of found) {
        const go = element('button', '▶ ' + stamp(row.start) + ' – ' + stamp(row.end))
        go.onclick = () => replay(row)
        clips.append(go)
      }
      say('扫描完成。请按实际画面确认每一球，片段不会自动记分。')
    } catch {
      if (scanning === job) say('未能读取画面变化，可继续手动记分。', true)
    } finally {
      if (scanning === job) { scanning = null; $('scan').textContent = '自动找片段' }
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
    item.player.pause()
    item.player.removeAttribute('src')
    item.player.load()
    item.player.remove()
    URL.revokeObjectURL(item.url)
  }

  function detach() {
    stopScan()
    const old = media
    media = mark = until = null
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

  async function openVideo(file) {
    if (media) throw new Error('换片前请保存本局，再点「新一局」。')
    if (!file.size) throw new Error('这份录像是空的。')
    const title = await key(file)
    if (draft && draft.base.title !== title) throw new Error('这段录像与进度不匹配，请选择当时使用的同一份文件。')
    const player = document.createElement('video')
    player.controls = true
    player.preload = 'auto'
    player.playsInline = true
    player.disableRemotePlayback = true
    player.setAttribute('aria-label', '比赛录像')
    const next = {player, url: URL.createObjectURL(file), name: file.name}
    try {
      await playable(player, next.url)
      if (draft && project().rows.at(-1)?.end > Math.floor(player.duration * 1000)) {
        throw new Error('录像短于进度，请检查文件。')
      }
      if (!draft) saved = draft = book.create({...config, title})
    } catch (e) { dispose(next); throw e }
    media = next
    $('help').open = false
    $('screen').append(player)
    $('rate').value = '1'
    player.ontimeupdate = () => {
      if (media === next && until !== null && now() >= until) {
        const end = until
        until = null
        player.pause()
        player.currentTime = end / 1000
      }
    }
    player.onerror = () => {
      if (media !== next) return
      detach()
      render()
      say('录像读取中断，进度仍保留。请保存进度后重新选片。', true)
    }
    resume()
  }

  function resume() {
    const tail = project().rows.at(-1)
    if (media && tail) media.player.currentTime = tail.end / 1000
    say(!media ? '进度已恢复。请再选原录像，进度中没有视频。'
      : tail ? '已定位到最后一条记录。录像抽样匹配，请核对画面。'
      : '按播放开始，看到一球结束就点得分方。也可以先自动找片段。')
  }
  function leave() {
    return !dirty() || confirm('当前记录尚未保存。放弃这些改动吗？')
  }
  async function restore(file) {
    if (!file.size || file.size > 2097152) throw new Error('请选择简版下载的进度文件。')
    const loaded = await book.unpack(await file.text())
    const v = book.project(loaded)
    if (!/^简版-[0-9a-f]{40}$/.test(loaded.base.title) ||
        JSON.stringify(loaded.base.initial) !== '[0,0]' || loaded.base.target !== 21 ||
        loaded.ops.some(o => !['add','edit','undo','redo'].includes(o.action.type) ||
          (o.action.entry && (!Object.hasOwn(types, o.action.entry.choice) || o.action.entry.start === null)))) {
      throw new Error('请选择由羽迹简版保存的单局进度。')
    }
    if (media && (loaded.base.title !== draft.base.title ||
        v.rows.at(-1)?.end > Math.floor(media.player.duration * 1000))) {
      throw new Error('这份进度与录像不匹配。本局未更改，请先保存并开启新一局。')
    }
    if (!leave()) return
    stopScan()
    media?.player.pause()
    mark = until = null
    requested = null
    saved = draft = loaded
    resume()
  }

  async function open(file, isBook) {
    if (!file || busy) return
    busy = true
    progress()
    media?.player.pause()
    try {
      if (isBook) await restore(file)
      else await openVideo(file)
    } catch (e) {
      say(e.name === 'Error' ? e.message : '读取失败，请检查文件仍在本机且可以访问。', true)
      if (!isBook && !media) $('help').open = true
    } finally { busy = false; render() }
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
  $('save').onclick = async () => {
    const copy = draft
    try {
      const data = await book.pack(copy)
      download(data, '羽迹进度-' + copy.id.slice(0, 6) + '-' + copy.ops.length + '.json', 'application/json')
      if (copy === draft) {
        requested = copy
        progress()
        say('已请求下载进度。请检查下载目录，确认 JSON 已保存。若取消或失败，可重新保存。')
      }
    } catch (e) { say(e.message, true) }
  }
  $('confirmSave').onclick = () => {
    if (requested !== draft || busy) return
    saved = draft
    requested = null
    progress()
    say('下次点「打开进度」选择 JSON，再选同一份录像。')
  }
  $('export').onclick = () => {
    const v = project()
    const report = analyze(v)
    const lines = ['羽迹 · 本局报告', '我方 ' + v.points[0] + ' ∶ ' + v.points[1] + ' 对方',
      '本局手动记录，待确认不计分。快捷回看最多取前 8 秒，并非完整回合时长。',
      ...report.metrics.map(m => m.join('　')), report.message, '', '逐球记录']
    for (const [i, r] of v.rows.entries()) {
      lines.push([i + 1, book.clock(r.start) + ' – ' + book.clock(r.end),
        types[r.choice], r.score.join('∶'), r.note].join('　'))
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
    draft = saved = requested = null
    $('help').open = false
    render()
    say('请选择下一局录像，或打开一份已保存的进度。')
  }
  $('scan').onclick = scan
  $('rate').onchange = e => { media.player.playbackRate = Number(e.target.value) }
  for (const [id, delta] of [['back', -5], ['forward', 5]]) $(id).onclick = () => {
    until = null
    media.player.currentTime = Math.max(0, Math.min(media.player.duration, media.player.currentTime + delta))
  }
  $('mark').onclick = () => {
    if (mark === null && now() < (project().rows.at(-1)?.end || 0)) {
      return say('请在上一条记录结束之后再标起点。', true)
    }
    mark = mark === null ? now() : null
    until = null
    progress()
    say(mark === null ? '已取消起点。' : '起点已记下。播放到这球结束，点得分方或待确认。')
  }
  for (const choice of ['A', 'B', 'pending']) $(choice).onclick = () => point(choice)
  for (const type of ['undo', 'redo']) $(type).onclick = () => change({type})
  window.addEventListener('beforeunload', e => {
    if (dirty()) { e.preventDefault(); e.returnValue = true }
  })
  render()
})()

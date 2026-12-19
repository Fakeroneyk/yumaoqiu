'use strict'

;(() => {
  const button = document.querySelector('#refresh')
  const caption = button.querySelector('span')
  const library = document.querySelector('#library')
  const message = document.querySelector('#message')
  const description = document.querySelector('#description')
  const mode = document.querySelector('#mode')
  const count = document.querySelector('#count')
  const checked = document.querySelector('#checked')

  // Keep the operation name and its data boundary fixed. The host owns request IDs.
  const trusted = window === window.top && location.href === 'https://studio.invalid/'
  const bridge = trusted && window.chrome?.webview
  let pending = false
  let ready = false
  let previous = null

  function display({title, detail, access, busy = false, fault = false, retry = false}) {
    pending = busy
    button.hidden = fault && !retry
    button.setAttribute('aria-disabled', String(busy))
    caption.textContent = retry ? '重试' : '刷新'
    document.querySelector('.court').toggleAttribute('hidden', fault)
    document.querySelector('.alert').toggleAttribute('hidden', !fault)
    count.hidden = checked.hidden = busy || fault
    mode.textContent = access
    if (busy || fault) {
      count.textContent = ''
      checked.textContent = ''
      delete mode.dataset.access
    }
    message.textContent = title
    description.textContent = detail
    library.setAttribute('aria-busy', String(busy))
  }

  function failure(detail, retry = false) {
    display({title:'无法读取本机档案', detail, access:'读取失败', fault:true, retry})
    privacy.access('failed', retry)
  }

  function request() {
    if (pending || button.hidden || imports.busy()) return
    imports.reset()
    privacy.access('loading')
    display({title:'正在读取本机档案', detail:'请稍候…', access:'正在读取', busy:true})
    try {
      bridge.postMessage('archive.status')
    } catch {
      failure('本机服务连接中断，请重新打开羽迹。')
    }
  }

  function matches(value, keys) {
    return value !== null && typeof value === 'object' && !Array.isArray(value)
      && keys.length === Object.keys(value).length && keys.every(k => Object.hasOwn(value, k))
  }
  const nonnegative = n => Number.isSafeInteger(n) && n >= 0
  const validId = id => typeof id === 'string' && /^[a-zA-Z0-9_-]{1,64}$/.test(id)

  function accept(data) {
    if (!matches(data, ['id', 'ok', 'rev', 'result']) || data.ok !== true
        || !validId(data.id)
        || !nonnegative(data.rev) || !matches(data.result, ['archive','readOnly','recordings'])) return false
    const {archive, readOnly, recordings} = data.result
    return typeof archive === 'string' && /^[a-f0-9]{32}$/.test(archive)
      && typeof readOnly === 'boolean' && nonnegative(recordings) && recordings <= 2147483647
      && (!previous || previous.archive === archive && previous.rev <= data.rev && previous.id !== data.id)
  }

  function onStatus(event) {
    const data = event.data
    // Typed notifications can arrive during an archive read. Only the original
    // untyped archive envelope may settle that request.
    if (data && typeof data === 'object' && Object.hasOwn(data,'type')) {
      if (ready) {
        if (data.type === 'library' || data.type === 'import') imports.receive(data)
        else privacy.receive(data)
      }
      return
    }
    if (!pending) return
    if (!accept(data)) {
      if (matches(data, ['id','ok','error','retry','hint']) && validId(data.id) && data.id !== previous?.id
          && data.ok === false && data.retry === true) {
        if (data.error === 'BUSY' && data.hint === 'busy') {
          failure('档案正忙，请稍后重试。', true)
          return
        }
        if (data.error === 'NO_SPACE' && data.hint === 'space') {
          failure('磁盘空间不足。请腾出一些空间后重试。', true)
          return
        }
      }
      failure('请确认档案完整且有读取权限，再重新打开羽迹。')
      return
    }

    const {archive, readOnly, recordings} = data.result
    previous = {archive, id:data.id, rev:data.rev, readOnly, recordings}
    count.textContent = recordings + ' 段'
    checked.textContent = '最近读取 ' + new Date().toLocaleTimeString('zh-CN',{hour12:false})
    mode.dataset.access = readOnly ? 'read' : 'write'
    display({
      title: recordings === 0 ? '还没有录像' : '已读取录像库',
      detail: (readOnly ? '此窗口只读。' : '本机档案已打开。') + '列表尚未载入，暂不支持导入和播放录像。',
      access: readOnly ? '只读' : '可读写'
    })
    if (!ready) {
      try {
        bridge.postMessage('ui.ready')
        ready = true
      } catch {
        failure('本机服务连接中断，请重新打开羽迹。')
        return
      }
    }
    privacy.access(readOnly ? 'read' : 'write')
    imports.open()
  }


  // A list is usable only after a matching archive snapshot. The native host owns
  // the picker, tickets and cancellation. Renderer commands never include file data.
  function libraryPanel() {
    const get = id => document.getElementById(id)
    const pick = get('importPick')
    const catalog = get('catalog')
    const records = get('recordings')
    const empty = library.querySelector('.message')
    const prev = get('libraryPrev')
    const next = get('libraryNext')
    const panel = get('importPanel')
    const title = get('importTitle')
    const detail = get('importDetail')
    const cancel = get('importCancel')
    const progress = panel.querySelector('progress')
    const dialog = get('importDialog')
    const storage = get('storage')
    const start = get('importStart')
    const pageSize = 20
    const phases = {
      waiting:'正在等待文件稳定', probe:'正在检查视频', retry:'文件暂时不可读，稍后自动重试',
      copy:'正在复制录像', hash:'正在计算内容指纹', verify:'正在核对副本', commit:'正在保存到录像库'
    }
    const hints = {
      busy:'文件或档案正忙。请稍后重新选择录像。',
      space:'磁盘空间不足。请腾出空间后重试，或选择仅引用。',
      missing:'找不到原片。请确认文件位置后重新选择。',
      denied:'请检查读取权限，选择本机磁盘中的普通录像文件。',
      format:'无法完整解码。请检查文件是否完整，选择 H.264 或 HEVC 格式的 MP4 或 MOV 录像。',
      changed:'原片已发生变化。请等待写入完成后重新选择。',
      expired:'本次选择已过期。请重新选择录像并确认。',
      archive:'无法确认档案状态。请刷新录像库，核实后再试。',
      stale:'录像库已有更新。请刷新后重试。',
      conflict:'档案记录冲突。请刷新并核实录像库。',
      tool:'视频读取组件不可用。请检查应用文件是否完整。',
      timeout:'本机处理超时。请刷新录像库，确认结果后再试。',
      invalid:'本次操作无效。请重新选择录像。',
      partial:'未完成的临时副本需要核对。请检查原片后重试。'
    }
    let stage = 'closed'
    let seq = 0
    let selection = null
    let offset = 0
    let target = 0
    let outcome = ''
    let listTimer
    const validMode = value => value === 'managed' || value === 'reference'
    const modeText = value => value === 'managed' ? '托管副本' : '仅引用'
    const validName = name => typeof name === 'string' && name.trim().length > 0 && name.length <= 255
      && !/[<>:"/\\|?*\u0000-\u001f\u007f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]/u.test(name)
      && !/[. ]$/.test(name)
    const bytes = value => {
      const units = ['B','KiB','MiB','GiB','TiB','PiB']
      let unit = 0
      while (value >= 1024 && unit < units.length - 1) {
        value /= 1024
        unit++
      }
      return Number(value.toFixed(2)) + ' ' + units[unit]
    }
    const busy = () => !['closed','initial','idle'].includes(stage)
    function controls(value) {
      stage = value
      pick.disabled = stage !== 'idle' || previous.readOnly
      prev.disabled = stage !== 'idle' || offset === 0
      next.disabled = stage !== 'idle' || offset + pageSize >= previous.recordings
      button.disabled = busy()
      records.setAttribute('aria-busy',String(stage === 'paging'))
      cancel.hidden = !['starting','running','cancelling'].includes(stage)
      cancel.disabled = stage === 'cancelling'
    }

    function notify(text, note, tone = 'normal') {
      panel.hidden = false
      panel.dataset.tone = tone
      // The host polls several times a second. Keep unchanged status text stable
      // for assistive technology and avoid collapsing the progress bar each poll.
      if (title.textContent !== text) title.textContent = text
      if (detail.textContent !== note) detail.textContent = note
      get('transfer').hidden = stage !== 'running'
    }

    function reveal(element) {
      if (get('privacyDialog').open) return
      element.focus({preventScroll:true})
      const target = panel.contains(element) ? panel : element
      target.scrollIntoView({block:'nearest'})
    }

    function fail(hint) {
      clearTimeout(listTimer)
      const list = ['initial','sync','paging'].includes(stage)
      const canRetry = stage !== 'initial' && stage !== 'sync' && !(stage === 'paging' && hint === 'timeout')
      const wasSync = stage === 'sync'
      if (dialog.open) dialog.close()
      selection = null
      controls(canRetry ? 'idle' : 'closed')
      const oldRows = wasSync && previous.recordings > 0 ? '下方是导入前的列表。' : ''
      if (wasSync && previous.recordings === 0) {
        message.textContent = '需要刷新录像库'
        description.textContent = '刷新后可查看最新录像。'
      }
      notify(wasSync ? '导入结果已确认，列表未更新' : list ? '无法读取录像列表' : '导入未完成',
        oldRows + hints[hint], 'error')
      reveal(title)
    }

    function send(command) {
      try {
        bridge.postMessage(command)
      } catch {
        fail('archive')
      }
    }

    function validList(data) {
      if (!matches(data,['type','rev','offset','recordings','rows']) ||
          !nonnegative(data.rev) || !nonnegative(data.recordings) || data.recordings > 2147483647 ||
          data.offset !== target || !Array.isArray(data.rows) ||
          data.rows.length !== Math.min(pageSize, data.recordings - target) ||
          (target > 0 && data.rows.length === 0)) return false
      const added = stage === 'sync' && outcome === 'added'
      if (data.recordings !== previous.recordings + Number(added) ||
          data.rev < previous.rev || (added && data.rev === previous.rev) ||
          (stage !== 'sync' && data.rev !== previous.rev)) return false
      const seen = new Set()
      for (const row of data.rows) {
        if (!matches(row,['fingerprint','mode','name','size']) || !validName(row.name) ||
            !validMode(row.mode) || !nonnegative(row.size) || !row.size ||
            typeof row.fingerprint !== 'string' || !/^[a-f0-9]{64}$/.test(row.fingerprint) ||
            seen.has(row.fingerprint)) return false
        seen.add(row.fingerprint)
      }
      return true
    }

    function span(text, style) {
      const node = document.createElement('span')
      node.textContent = text
      node.className = style
      return node
    }

    function video(row) {
      const item = document.createElement('li')
      const info = span('','file')
      const name = span(row.name,'filename')
      const identity = span('','identity')
      const digest = row.fingerprint
      const short = span('SHA-256  ' + digest.slice(0,6) + '…' + digest.slice(-6),'digest')
      short.title = digest
      identity.append(name,short)
      info.append(dialog.querySelector('.film').cloneNode(true),identity)
      item.append(info,span(modeText(row.mode),'method ' + row.mode),span(bytes(row.size),'filesize'),
        span('未分析','analysis'))
      return item
    }

    function showList(data) {
      if (!['initial','sync','paging'].includes(stage)) return
      if (!validList(data)) {
        // Delayed pages cannot satisfy a new request or defeat its timeout.
        if (stage === 'initial') fail('archive')
        return
      }
      clearTimeout(listTimer)
      const paging = stage === 'paging'
      if (stage !== 'sync') panel.hidden = true
      const {recordings,rows,rev} = data
      previous = {...previous, recordings, rev}
      offset = target
      count.hidden = checked.hidden = false
      count.textContent = recordings + ' 段'
      checked.textContent = '最近读取 ' + new Date().toLocaleTimeString('zh-CN',{hour12:false})
      empty.hidden = recordings > 0
      catalog.hidden = !empty.hidden
      message.textContent = '还没有录像'
      description.textContent = previous.readOnly ? '请在可读写窗口中导入录像。'
        : '从本机选择一段 MP4 或 MOV 录像，保留原片。'
      pick.hidden = previous.readOnly
      const actionContainer = recordings ? button.parentElement : get('emptyAction')
      actionContainer.append(pick)
      button.classList.toggle('secondary',!pick.hidden)
      records.replaceChildren(...rows.map(video))
      get('pagination').hidden = recordings <= pageSize
      get('range').textContent = recordings ? (offset+1) + '–' + (offset+rows.length) + ' 段' : ''
      controls('idle')
      if (paging) reveal(records)
    }

    function waitForPage(stage, requested) {
      controls(stage)
      target = requested
      clearTimeout(listTimer)
      listTimer = setTimeout(() => fail('timeout'), 15000)
    }

    function turn(delta) {
      if (stage !== 'idle' || (delta < 0 ? prev : next).disabled) return
      waitForPage('paging', offset + delta)
      notify('正在读取录像列表','请稍候…')
      send(delta < 0 ? 'library.prev' : 'library.next')
    }

    function storageInfo() {
      const copy = storage.querySelector('input:checked').value === 'managed'
      const {size,free,copyBytes} = selection
      const reserve = 256 * 1024
      // Subtract first so even the largest permitted file retains byte precision.
      const available = free - reserve
      const short = copy && available < copyBytes
      const verify = copyBytes < size ? '先核验已复制的部分。' : ''
      const plan = copy ? verify + '预计写入 ' + bytes(copyBytes) + ' · 预留 ' + bytes(reserve) : '不占用副本空间'
      get('spaceNote').textContent = plan + ' · 本机可用 ' + bytes(free)
      const warning = get('spaceError')
      if (short) {
        const gap = copyBytes - available
        const amount = Number.isSafeInteger(gap) ? '，还差 ' + bytes(gap) : ''
        warning.textContent = '空间不足' + amount + '。可改选仅引用。'
      }
      warning.hidden = !short
      start.disabled = short
    }

    function confirm(data) {
      selection = data
      controls('confirm')
      panel.hidden = true
      if (storage.querySelector('template')) {
        const options = storage.querySelector('template')
        options.replaceWith(options.content.cloneNode(true))
      }
      storage.querySelector('input[value=managed]').checked = true
      get('selectedName').open = false
      get('selectedFile').textContent = data.name
      get('selectedFile').title = data.name
      get('fullName').textContent = data.name
      get('selectedSize').textContent = bytes(data.size) + ' · 请在 5 分钟内确认'
      storageInfo()
      dialog.showModal()
      dialog.querySelector('.panel-body').scrollTop = 0
    }

    function stop() {
      if (!['confirm','starting','running'].includes(stage)) return
      const active = stage !== 'confirm'
      if (dialog.open) dialog.close()
      // Reject any success before the user has actually requested an import.
      controls(active ? 'cancelling' : 'abandon')
      notify('正在取消', active ? '正在核对本次导入结果。' : '正在撤销本次选择。')
      reveal(title)
      send('library.cancel')
    }

    function progressOf(data) {
      if (stage === 'cancelling') return
      const reframe = stage === 'starting' || Boolean(data.total) !== progress.hasAttribute('value')
      controls('running')
      notify(phases[data.phase] || '正在准备导入', modeText(selection.mode) + ' · ' + selection.name, 'progress')
      if (data.total) {
        const ratio = data.done / data.total
        progress.max = data.total
        progress.value = data.done
        get('transferBytes').textContent = Math.floor(ratio*100) + '% · ' + bytes(data.done) + ' / ' + bytes(data.total)
      } else {
        progress.removeAttribute('value')
        get('transferBytes').textContent = ''
      }
      if (reframe && document.activeElement === cancel) panel.scrollIntoView({block:'nearest'})
    }

    function finish(data) {
      if (dialog.open) dialog.close()
      if (data.state === 'cancelled') {
        controls('idle')
        notify('已取消','原片和已有录像均已保留。')
        reveal(pick)
      } else {
        outcome = data.state
        // A commit invalidates the previous count immediately. It may take
        // another request (or a manual refresh) to get the new first page.
        count.hidden = checked.hidden = true
        if (previous.recordings === 0) {
          message.textContent = '正在更新录像列表'
          description.textContent = '请稍候。如果未能更新，请刷新录像库。'
        }
        waitForPage('sync',0)
        notify(outcome === 'duplicate' ? '录像库中已有相同内容' : '已导入录像',
          selection.name + ' · ' + modeText(data.mode || selection.mode) + ' · 未分析','success')
        reveal(title)
      }
      selection = null
    }

    function validUpdate(data) {
      return matches(data,['type','seq','state','name','size','free','copyBytes','mode','phase','done','total','hint'])
        && (data.name === '' || validName(data.name))
        && (data.mode === '' || validMode(data.mode))
        && (data.phase === '' || typeof data.phase === 'string' && Object.hasOwn(phases,data.phase))
        && [data.size,data.free,data.done,data.total].every(nonnegative) && data.done <= data.total
        && nonnegative(data.copyBytes) && (data.state === 'selected' ? data.copyBytes <= data.size : data.copyBytes === 0)
        && (data.state === 'failed' ? typeof data.hint === 'string' && Object.hasOwn(hints,data.hint)
          : data.hint === '')
    }

    function update(data) {
      if (!nonnegative(data.seq) || data.seq <= seq || stage === 'idle') return
      const transferring = ['starting','running','cancelling'].includes(stage)
      if (!(data.state === 'failed' ||
          (data.state === 'selected' && stage === 'picking') ||
          (data.state === 'cancelled' && (stage === 'picking' || selection)) ||
          (transferring && ['running','added','duplicate'].includes(data.state)))) return
      if (!validUpdate(data)) {
        if (stage === 'picking') fail('invalid')
        return
      }
      seq = data.seq
      if (data.state === 'failed') {
        fail(data.hint)
      } else if (data.state === 'selected') {
        if (!data.name || !data.size || data.mode !== 'managed') fail('invalid')
        else confirm(data)
      } else if (data.state === 'running') {
        progressOf(data)
      } else {
        finish(data)
      }
    }

    pick.addEventListener('click', () => {
      if (stage !== 'idle' || previous.readOnly) return
      controls('picking')
      notify('请选择本机录像','在 Windows 文件选择器中选择一段录像。')
      send('library.pick')
    })
    prev.addEventListener('click', () => turn(-pageSize))
    next.addEventListener('click', () => turn(pageSize))
    storage.addEventListener('change',storageInfo)
    dialog.addEventListener('cancel', event => { event.preventDefault(); stop() })
    get('importBack').addEventListener('click',stop)
    cancel.addEventListener('click',stop)
    start.addEventListener('click', () => {
      if (stage !== 'confirm' || start.disabled) return
      const value = storage.querySelector('input:checked').value
      if (!validMode(value)) return
      selection = {...selection, mode:value}
      dialog.close()
      controls('starting')
      notify('正在准备导入',modeText(value) + ' · ' + selection.name,'progress')
      reveal(cancel)
      send('library.import:' + value)
    })

    return {
      busy,
      reset() {
        clearTimeout(listTimer)
        stage = 'closed'
        selection = null
        button.disabled = false
        button.classList.remove('secondary')
        pick.hidden = catalog.hidden = panel.hidden = true
        empty.hidden = false
        records.replaceChildren()
      },
      open() {
        target = 0
        controls('initial')
      },
      receive(data) {
        if (pending || stage === 'closed') return
        if (data.type === 'library') showList(data)
        else update(data)
      }
    }
  }

  function privacyPanel() {
    const menu = document.querySelector('#privacyMenu')
    const dialog = document.querySelector('#privacyDialog')
    const body = dialog.querySelector('.panel-body')
    const check = document.querySelector('#privacyInspect')
    const relax = document.querySelector('#privacyRelax')
    const tighten = document.querySelector('#privacyTighten')
    const label = document.querySelector('#privacyLabel')
    const summary = document.querySelector('#privacyStatus')
    const stateText = document.querySelector('#privacyState')
    const noticeText = document.querySelector('#privacyNotice')
    const accessText = document.querySelector('#privacyAccess')
    let archive = 'loading'
    let canRetryArchive = false
    let faultRequest = false
    let policy = null
    let latest = null
    let waiting = ''
    let tightenFrom = -1
    let warning = ''
    let timer

    function valid(data) {
      return matches(data, ['type','enabled','generation','canRelax','pending','saved','notice'])
        && data.type === 'privacy' && nonnegative(data.generation)
        && ['ready','changed','cancelled','denied','failed'].includes(data.notice)
        && [data.enabled,data.canRelax,data.pending,data.saved].every(v => typeof v === 'boolean')
        && (!data.canRelax || data.enabled && data.saved && !data.pending)
        && (data.enabled || data.saved && !data.pending && data.notice !== 'failed')
        && (!latest || data.generation > latest.generation ||
          data.generation === latest.generation && (!latest.enabled || data.enabled))
    }

    function render(reveal = false) {
      const previousFocus = document.activeElement
      const readonly = archive === 'read'
      const unavailable = archive === 'failed' || archive === 'loading'
      const saving = policy?.pending || Boolean(waiting)
      const syncError = policy && (!policy.saved || policy.notice === 'failed')
      let tone = 'unknown', badge = '待核实', title = '隐私状态待核实'
      let note = warning || '尚未收到本机状态。请检查状态，当前禁止外发。'
      if (waiting || policy?.pending) {
        badge = '更新中'
        title = waiting === 'privacy.inspect' ? '正在检查状态' : '隐私模式更新中'
        note = waiting === 'privacy.set:off' ? '请在 Windows 确认窗口中选择。未经确认不会关闭保护。'
          : '正在等待本机确认，当前禁止外发。'
        if (policy?.pending && !policy.saved) note += '保存结果待核实。'
      } else if (syncError) {
        tone = 'error'
        badge = '未同步'
        title = '本窗口保护已开启，设置未同步'
        note = '无法确认其他窗口是否已同步。请重新同步保护。'
      } else if (policy) {
        tone = policy.enabled ? 'on' : 'off'
        badge = policy.enabled ? '已开启' : '已关闭'
        title = policy.enabled ? '隐私模式已开启' : '隐私模式已关闭，仍然离线'
        note = policy.enabled ? '外部请求已阻止，仍可在本机查看档案。' : '未授予任何发送权限。可随时重新开启保护。'
        if (policy.notice === 'cancelled') note = '已取消本次申请，原设置保持不变。'
        if (policy.notice === 'denied') note = '本次操作未获准，请检查最新状态。'
      }
      if (archive === 'failed') {
        tone = 'error'
        badge = '待核实'
        title = '档案状态异常'
        const guide = canRetryArchive ? '请返回录像库重试读取档案。' : '请检查读取权限后重新打开羽迹。'
        if (faultRequest) {
          note = '已请求开启保护，尚无法核实同步。' + guide
          if (waiting) note = '已请求开启保护，正在等待本机回复，尚无法核实同步。' + guide
        } else {
          note = (warning || '无法核实保护是否已同步。') + guide
        }
      } else if (archive === 'loading') {
        tone = 'unknown'
        badge = '待核实'
        title = '正在读取档案'
        note = waiting === 'privacy.set:on' ? '已请求开启保护，尚无法核实同步。'
          : '档案核实前不能申请关闭隐私模式。'
      }
      const changed = stateText.textContent !== title || noticeText.textContent !== note
      menu.disabled = !ready
      menu.dataset.state = summary.dataset.state = tone
      label.textContent = badge
      stateText.textContent = title
      noticeText.textContent = note
      accessText.hidden = !readonly
      accessText.textContent = readonly ? '此窗口只读。可以开启保护，不能申请关闭。' : ''

      check.hidden = unavailable
      check.disabled = unavailable || Boolean(waiting)
      relax.hidden = !(archive === 'write' && !saving && !syncError && policy?.canRelax)
      tighten.hidden = !saving && !syncError && !unavailable && policy?.enabled === true
      tighten.disabled = waiting === 'privacy.set:on' || faultRequest
      tighten.textContent = syncError && !saving ? '重新同步保护' : '开启隐私模式'
      if (dialog.open && [check,tighten,relax].includes(previousFocus)
          && (previousFocus.disabled || previousFocus.hidden)) {
        if (check.disabled) document.querySelector('#privacyClose').focus()
        else check.focus()
      }
      if (dialog.open && (reveal || changed)) body.scrollTop = 0
    }

    function clearRequest() {
      clearTimeout(timer)
      waiting = ''
      tightenFrom = -1
    }

    function unknown(reason) {
      clearRequest()
      policy = null
      warning = reason
      render()
    }

    function send(command) {
      if (!ready || !dialog.open) return
      clearRequest()
      waiting = command
      if (command === 'privacy.set:on') {
        tightenFrom = latest?.generation ?? -1
        faultRequest = archive === 'failed'
      }
      render(true)
      timer = setTimeout(() => unknown('未收到本机回复。请再次检查状态，当前禁止外发。'),10000)
      try {
        bridge.postMessage(command)
      } catch {
        faultRequest = false
        unknown('无法联系本机服务，请重新打开羽迹。')
      }
    }

    menu.addEventListener('click', () => {
      dialog.showModal()
      body.scrollTop = 0
    })
    document.querySelector('#privacyClose').addEventListener('click', () => dialog.close())
    check.addEventListener('click', () => {
      if (!check.disabled) send('privacy.inspect')
    })
    relax.addEventListener('click', () => {
      if (!relax.hidden) send('privacy.set:off')
    })
    tighten.addEventListener('click', () => {
      if (!tighten.hidden && !tighten.disabled) send('privacy.set:on')
    })

    return {
      access(value, retry = false) {
        archive = value
        canRetryArchive = retry
        if (value === 'failed') {
          policy = null
          warning = ''
          faultRequest = waiting === 'privacy.set:on'
        } else if (value !== 'loading') {
          faultRequest = false
        }
        render()
      },
      receive(data) {
        if (!valid(data)) {
          // Invalid or stale notifications cannot answer an outstanding request.
          if (!waiting) unknown('状态异常或已过期，请重新检查。当前禁止外发。')
          return
        }
        // With no verified archive, even a host reply cannot confirm a save.
        // Leave the button locked until the archive is available again.
        if (archive === 'failed') {
          if (faultRequest && data.enabled && !data.pending && !data.saved) {
            clearRequest()
            render(true)
          }
          return
        }
        // A superseded inspection can return the previous generation's failure.
        // Require a newer protected result, or let the original timeout recover.
        if (waiting === 'privacy.set:on' && (!data.enabled || data.generation <= tightenFrom)) return
        if (waiting !== 'privacy.set:on' || !data.pending) clearRequest()
        warning = ''
        latest = policy = data
        render()
      }
    }
  }

  const privacy = privacyPanel()
  const imports = libraryPanel()
  if (bridge && typeof bridge.addEventListener === 'function' && typeof bridge.postMessage === 'function') {
    document.querySelector('.privacy').hidden = false
    bridge.addEventListener('message', onStatus)
    button.addEventListener('click', request)
    request()
  } else {
    failure('请从羽迹桌面应用打开录像库。')
  }
})()

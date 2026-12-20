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
        if (['library','import','catalog','history','source','sample','quality','qualityReturn'].includes(data.type)
            || data.type === 'camera' || data.type === 'cameraGrant')
          imports.receive(data)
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
    let search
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
      get('qualityLookup').disabled = stage !== 'idle'
      pick.disabled = stage !== 'idle' || previous.readOnly
      prev.disabled = stage !== 'idle' || offset === 0
      next.disabled = stage !== 'idle' || offset + pageSize >= (search?.matchesCount() ?? previous.recordings)
      button.disabled = busy()
      records.setAttribute('aria-busy',String(stage === 'paging' || stage === 'finding'))
      search?.lock(stage)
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
      const guidance = hint === 'unverified'
        ? '无法核验选片后原片是否发生变化。请重新选择录像，或改用其他本机磁盘上的副本。'
        : hints[hint]
      notify(wasSync ? '导入结果已确认，列表未更新' : list ? '无法读取录像列表' : '导入未完成',
        oldRows + guidance, 'error')
      reveal(title)
    }

    function send(command) {
      try {
        bridge.postMessage(command)
      } catch {
        fail('archive')
      }
    }

    function validIdentity(row) {
      return validName(row.name) && validMode(row.mode) && nonnegative(row.size) && row.size > 0 &&
        typeof row.fingerprint === 'string' && /^[a-f0-9]{64}$/.test(row.fingerprint)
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
        if (!matches(row,['fingerprint','mode','name','size']) || !validIdentity(row) ||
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

    function video(row, index) {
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
      search.decorate(item, row, index)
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
      if (recordings && !search) search = catalogTools()
      search?.legacy(!paging)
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
      if (search?.matchesCount() !== undefined) {
        search.turnTo(offset + delta)
        return
      }
      waitForPage('paging', offset + delta)
      notify('正在读取录像列表','请稍候…')
      send(delta < 0 ? 'library.prev' : 'library.next')
    }

    // Display milliseconds never identify a source frame. Do not wrap at 24 hours.
    function durationText(ms) {
      ms = BigInt(ms)
      if (ms === 0n) return '不足 1 毫秒'
      const pad = n => String(n).padStart(2,'0')
      const seconds = ms / 1000n
      const minutes = seconds / 60n
      return [minutes / 60n, minutes % 60n, seconds % 60n].map(pad).join(':') +
        '.' + String(ms % 1000n).padStart(3,'0')
    }

    function validInspection(data, row) {
      const {width,height,rotation,frames,stream} = data
      const dimension = n => nonnegative(n) && n >= 1 && n <= 8192
      return matches(data,['type','seq','state','fingerprint','mode','recordings','rev',
        'codec','width','height','rotation','frames','stream','durationMs']) &&
        data.state === 'inspected' && data.mode === row.mode && data.fingerprint === row.fingerprint &&
        data.recordings === previous.recordings && data.rev === previous.rev && data.rev < 1e12 &&
        ['h264','hevc'].includes(data.codec) && dimension(width) && dimension(height) &&
        width * height <= 8192 * 4320 && ['0','90','180','270','unknown'].includes(rotation) &&
        nonnegative(frames) && frames >= 1 && frames <= 20000000 &&
        nonnegative(stream) && stream <= 31 && nonnegative(data.durationMs)
    }

    // Live samples and saved checks share the same exact source clock and answer labels.
    const limit = 9223372036854775807n
    function decimal(value, signed = false) {
      return typeof value === 'string' && value.length <= 20 &&
        (signed ? /^(?:0|-?[1-9][0-9]*)$/ : /^(?:0|[1-9][0-9]*)$/).test(value) &&
        BigInt(value) >= -limit && BigInt(value) <= limit
    }
    const qualityTitles = {court:'全场', feet:'脚底', far:'远端球员', shake:'抖动'}
    const qualityLabel = (key,value)=>value === 'unknown' ? '待核' :
      key === 'shake' ? (value === 'good' ? '稳定' : '有抖动') : value === 'good' ? '看得清' : '需要调整'

    const clipKeys = ['stream','startTicks','stopTicks','firstPts','frames']
    function validClip(c) {
      if (!matches(c,clipKeys) || !nonnegative(c.stream) || c.stream > 31 ||
          !nonnegative(c.frames) || c.frames < 1 || c.frames > 1024 ||
          !decimal(c.startTicks) || !decimal(c.stopTicks) || !decimal(c.firstPts,true)) return false
      const begin = BigInt(c.startTicks), width = BigInt(c.stopTicks)-begin, pts = BigInt(c.firstPts)
      return width >= BigInt(c.frames) && width <= 600000n && pts-begin >= -limit && pts+width <= limit
    }

    // Only the native host can compare revisions and take final confirmation.
    // Keep one request while its underlying page is inert. No page message
    // authorizes a commit or includes an operation ID or original-file path.
    function reviewTools() {
      const dialog = get('qualityProgress')
      const cancel = get('qualityCancel')
      const lookup = get('qualityLookup')
      const notice = get('qualityNotice')
      const updates = get('qualityUpdates')
      const wait = get('qualityWait')
      const titles = {preview:'正在核对保存内容',restore:'正在对照旧版',lookup:'正在查证上次核对'}
      const reasons = {
        busy:'档案正忙，请稍后再试。', stale:'档案已有更新，请刷新录像库。',
        expired:'对照已过期，请重新核对。', invalid:'未能核实本次操作，请刷新后查证。',
        archive:'未能核实档案，请刷新录像库。', readonly:'只读窗口不能保存或确认清理。',
        unsupported:'此档案不支持保存拍摄核对。', unchanged:'本次判断与档案相同，无需保存。',
        current:'所选已是本段现版。', conflict:'档案中的操作尚待查证，请返回录像库。'
      }
      let next = 0
      let task = null
      let unresolved = false

      function announce(text, outstanding, warning = false) {
        unresolved = outstanding
        lookup.hidden = !outstanding
        const extra = outstanding ? '上次核对仍待查证，暂不能保存新核对。' : ''
        notice.textContent = text + extra
        updates.dataset.warning = String(outstanding || warning)
        updates.hidden = !notice.textContent
      }

      function valid(data) {
        if (!matches(data,['type','seq','state','hint','pending','rev','version','generation']) ||
            !['saved','failed','cancelled','none','returned','discarded','pending'].includes(data.state) ||
            typeof data.hint !== 'string' || data.hint && !Object.hasOwn(reasons,data.hint) ||
            typeof data.pending !== 'boolean' || !nonnegative(data.rev) ||
            data.rev < previous.rev || data.rev >= 1e12) return false
        if (data.state === 'saved') {
          if (!task || !nonnegative(data.version) || data.version < 2 || data.version > data.rev || data.hint ||
              !task.cancelled && document.documentElement.dataset.qualityRequest !== task.command ||
              task.kind === 'preview' && !task.sample.verifiedClose) return false
          if (task.kind === 'lookup') return data.generation === 0 && !task.offered &&
            (!previous.readOnly || data.pending)
          return data.rev === previous.rev+1 && data.version === data.rev &&
            data.generation === (task.draft?.generation ?? 0)
        }
        if (data.rev !== previous.rev || data.version !== 0 || data.generation !== 0 ||
            data.state === 'pending' && !data.pending || data.state === 'none' && data.pending) return false
        if (!task) return data.rev === previous.rev && ['pending','none'].includes(data.state)
        if (task.kind === 'lookup') {
          if (data.state === 'returned') return task.received && !data.pending && !data.hint
          if (task.offered) return data.pending && ['failed','cancelled','pending'].includes(data.state)
          if (data.state === 'discarded') return !previous.readOnly && !data.pending
          return true
        }
        return data.rev === previous.rev && ['cancelled','pending','failed'].includes(data.state)
      }

      function settle(data) {
        const current = task
        clearTimeout(current.timer)
        task = null
        delete document.documentElement.dataset.qualityRequest
        delete document.documentElement.dataset.qualityHandoff
        dialog.close()
        const saved = data.state === 'saved'
        const updated = previous.rev !== data.rev
        const result = {
          saved:(current.kind === 'restore' ? '已恢复，另存为修订 ' : '拍摄核对已保存，修订 ')+data.version+'。',
          cancelled:'已取消。', none:'没有待查的核对。', pending:'',
          returned:'已取回上次的选择，请在对应录像中重新核对。', discarded:'已放弃未发布的核对。',
          failed:'未能核实本次操作，请刷新后查证。'
        }
        const text = current.offered && data.hint === 'conflict' ?
          '未能取回选择。请先核实同段草稿，已有草稿未被覆盖。' : reasons[data.hint] || result[data.state]
        announce(text,data.pending,data.state === 'failed')
        if (current.kind === 'lookup') controls('idle')
        current.finish?.(saved && !current.cancelled, notice.textContent, updated)
        if (updated) {
          previous = {...previous,rev:data.rev}
          if (search && previous.recordings) search.refreshQuality()
          else reveal(notice)
        } else if (current.kind === 'lookup') reveal(notice)
      }

      function failed() {
        settle({state:'failed',hint:'invalid',version:0,rev:previous.rev,pending:true})
      }

      function receive(data) {
        if (!task) {
          if (data.type === 'quality' && data.seq === 0 && ['none','pending'].includes(data.state) &&
              valid(data)) announce(reasons[data.hint] || '',data.pending)
          return
        }
        if (data.seq !== task.seq) return
        if (data.type === 'qualityReturn') {
          if (task.kind !== 'lookup' || task.offered || task.cancelled) return
          task.offered = true
          task.received = !previous.readOnly && document.documentElement.dataset.qualityRequest === task.command &&
            search?.takeDraft(data)
          if (task.received) document.documentElement.dataset.qualityHandoff = String(task.seq)
          try { bridge.postMessage((task.received ? 'quality.received:' : 'quality.conflict:')+task.seq) }
          catch { failed() }
          return
        }
        if (valid(data)) settle(data)
        else failed()
      }

      function start(kind,values=[],details={}) {
        if (task || next >= 2147483647 || (kind !== 'lookup' && (previous.readOnly || unresolved))) return
        task = {kind,seq:++next,...details}
        task.command = ['quality.'+kind,task.seq,...values].join(':')
        if (kind === 'lookup') controls('lookup')
        task.prepare?.()
        document.documentElement.dataset.qualityRequest = task.command
        get('qualityStep').textContent = titles[kind]
        wait.textContent = kind === 'lookup' ? '只查证上次的操作，不会重新发送。' :
          '请在桌面对照窗口中确认。取消会保留草稿，已提交的操作需等待结果。'
        cancel.disabled = false
        dialog.showModal()
        cancel.focus()
        try { bridge.postMessage(task.command) }
        catch { failed() }
      }

      function stop() {
        if (!task || task.cancelled) return
        task.cancelled = true
        delete document.documentElement.dataset.qualityRequest
        cancel.disabled = true
        wait.textContent = '正在取消。若已提交，请等待核实结果。'
        // A lost notification must not lock this page forever. Never infer
        // success or start a new write while the previous outcome is unknown.
        const cancelled = task
        task.timer = setTimeout(()=>{ if (task === cancelled) failed() },60000)
        try { bridge.postMessage('quality.cancel:'+task.seq) }
        catch { failed() }
      }

      cancel.addEventListener('click',stop)
      dialog.addEventListener('cancel',event=>{ event.preventDefault(); stop() })
      lookup.addEventListener('click',()=>{
        if (stage === 'idle' && unresolved) start('lookup')
      })
      return {start,receive,stop,busy:()=>!!task,pending:()=>unresolved,
        reset(){ updates.hidden = true }}
    }
    const review = reviewTools()

    // A sample is valid only inside the inspection which supplied its row.
    // Keep 64-bit source ticks as integers; only the small playback window uses seconds.
    function sampleTools(nextSequence, invalidate) {
      const panel = get('samplePanel')
      const picker = get('samplePicker')
      const start = get('sampleStart')
      const open = get('sampleOpen')
      const end = get('sampleEnd')
      const close = get('sampleClose')
      const player = get('samplePlayer')
      const play = get('samplePlay')
      const seek = get('sampleSeek')
      const status = get('sampleStatus')
      const interval = get('sampleInterval')
      const pts = get('samplePts')
      const time = get('sampleTime')
      const baseKeys = ['type','seq','state']
      const rate = 120000
      const guidance = {
        expired:'样片已过期，请重新生成。', cancelled:'已取消生成。', busy:'文件正忙，请稍后重试。',
        changed:'原片已变化，请关闭并刷新录像库后重新检查。', origin:'找不到原片位置，请先核对原片。',
        missing:'找不到录像，请确认文件位置。', denied:'无法读取录像，请确认本机读取权限。',
        timeout:'生成或读取超时，请稍后重试。', space:'本机空间不足，请腾出空间后重试。',
        invalid:'请选择录像范围内的起点。', format:'无法生成样片，请检查录像的编码和帧时间。',
        playback:'无法播放样片。请重新生成，或检查系统是否支持 H.264 播放。',
        malformed:'无法核实样片，请关闭并刷新录像库。', partial:'样片未完整生成，请重试。'
      }
      let inspected
      let job

      // Drafts contain plain values only. A new lease may access a matching
      // draft but it cannot inherit the old lease's evidence or confirmations.
      function qualityTools() {
        const root = get('quality')
        const toggle = get('qualityOpen')
        const body = get('qualityBody')
        const motion = get('qualityMotion')
        const restore = get('qualityRestore')
        const discard = get('qualityDiscard')
        const confirm = get('qualityConfirm')
        const preview = get('qualityPreview')
        const skipMotion = get('qualitySkipMotion')
        const feedback = get('qualityFeedback')
        const leave = get('qualityLeave')
        const saved = get('qualitySaved')
        const scope = get('inspectScope')
        const ledger = new Map()
        const titles = qualityTitles
        const keys = Object.keys(titles)
        const groups = keys.map(key=>{
          const group = body.querySelector('[data-quality="'+key+'"]')
          return {key, radios:group.querySelectorAll('input[type="radio"]'), withdraw:group.querySelector('[data-withdraw]'),
            undo:group.querySelector('[data-undo]'), result:group.querySelector('[data-result]')}
        })
        let session = null
        let question = null
        let generation = 0
        const blank = ()=>({value:'unknown', withdrawn:false, confirmed:false})
        const perKey = init=>Object.fromEntries(keys.map(k=>[k,init(k)]))
        const label = qualityLabel
        const summary = rows=>keys.map(k=>titles[k]+' · '+
          (rows[k].withdrawn ? '撤回至待核' : label(k,rows[k].value))).join('，')
        const access = ()=>previous.readOnly ? '只读窗口，核对结果不会保存。' : '仅在本窗口暂存，尚未保存到档案。'
        const current = ()=>session && session.active && job && !job.closing && job.video &&
          job.seq === session.seq && inspected?.seq === session.inspection && !inspected.invalid &&
          inspected.rev === previous.rev && inspected.archive === previous.archive && stage === 'source'
        const editable = ()=>current() && !review.busy() && !session.waiting && !session.prior &&
          !job.seeking && !job.video.seeking && !leave.open && !body.hidden
        const known = item=>item.value !== 'unknown'
        const edited = item=>known(item) || item.withdrawn
        const observed = ()=>session.continuous && motion.checked

        function updateLedger() {
          document.documentElement.dataset.qualityDirty = String(ledger.size > 0)
          const hint = get('qualityHint')
          hint.hidden = !ledger.size
          hint.textContent = ledger.size ? '本窗口有 '+ledger.size+' 段未保存的拍摄核对，可在对应录像中找回。' : ''
        }

        function shortcuts(focus) {
          saved.replaceChildren()
          saved.hidden = true
          if (job || !inspected || inspected.invalid) return
          for (const item of ledger.values()) {
            if (item.fingerprint !== inspected.fingerprint || item.archive !== inspected.archive ||
                item.stream !== inspected.stream) continue
            const link = document.createElement('button')
            link.type = 'button'
            link.className = 'secondary'
            link.textContent = '重新核对 · '+item.interval
            link.addEventListener('click',()=>{
              if (review.busy() || !saved.contains(link) || saved.hidden || job) return
              if (item.position !== 'end') start.value = item.position
              begin(item.position === 'end')
            })
            saved.append(link)
            saved.hidden = false
            if (item === focus) reveal(link)
          }
        }

        function record() {
          const s = session
          if (s.reference || keys.some(k=>edited(s.rows[k]) || s.history[k].length)) {
            ledger.set(s.id,{...s.descriptor,rows:perKey(k=>({...s.rows[k]})),reference:s.reference,
              generation:++generation})
          } else ledger.delete(s.id)
          updateLedger()
          render()
        }

        function takeDraft(data) {
          if (!matches(data,['type','seq','fingerprint','clip','choices']) ||
              typeof data.fingerprint !== 'string' || !/^[a-f0-9]{64}$/.test(data.fingerprint) ||
              !validClip(data.clip) || !Array.isArray(data.choices) || data.choices.length !== keys.length ||
              !keys.every((_,i)=>['keep','unknown','good','adjust'].includes(data.choices[i])) ||
              data.choices.every(choice=>choice === 'keep')) return false
          const {fingerprint,choices,clip} = data
          const {stream,startTicks,stopTicks,firstPts,frames} = clip
          const {archive} = previous
          const id = [archive,fingerprint,stream,firstPts,startTicks,stopTicks,frames].join('/')
          if (ledger.has(id)) return false
          const rows = perKey(k=>{
            const value = choices[keys.indexOf(k)]
            return value === 'keep' ? blank() : {value,withdrawn:value === 'unknown',confirmed:false}
          })
          if (frames === 1 && known(rows.shake)) return false
          const ms = (BigInt(startTicks)+59n)/60n
          // An input in milliseconds is just a shortcut. Only the matching
          // first PTS, exact ticks, stream and frame count can retrieve it.
          const position = ms*60n >= BigInt(stopTicks) ? 'end' :
            String(ms/1000n)+'.'+String(ms%1000n).padStart(3,'0')
          const clock = tick=>tick === '0' ? '00:00:00.000' : durationText(BigInt(tick)/60n)
          const interval = clock(startTicks)+' – '+clock(stopTicks)+' · '+frames+' 帧'
          ledger.set(id,{archive,fingerprint,stream,interval,position,rows,reference:null,generation:++generation})
          updateLedger()
          return true
        }

        function canPreview() {
          if (!editable() || previous.readOnly || review.pending() || session.reference) return false
          const draft = ledger.get(session.id)
          return draft && draft.generation <= 2147483647 &&
            keys.some(k=>edited(session.rows[k])) &&
            keys.every(k=>!edited(session.rows[k]) || session.rows[k].confirmed) &&
            (!known(session.rows.shake) || observed())
        }

        function compare() {
          if (!canPreview()) return
          const {id,seq,inspection} = session
          const draft = ledger.get(id)
          const choices = keys.map(k=>edited(draft.rows[k]) ? draft.rows[k].value : 'keep')
          review.start('preview',[seq,inspection,draft.generation,choices.join(','),Number(known(draft.rows.shake))],{
            draft,sample:job,
            prepare() {
              // Native PrepareAsync needs the still-valid lease. Revoke the
              // renderer immediately, but let the host own this one close.
              job.closing = true
              clear(job)
              show('closing','正在关闭样片，草稿已保留…')
              arm(job,20000)
            },
            finish(success,text,updated) {
              const closed = !job
              if (!closed && job.seq === seq) {
                job.closing = false
                release()
              }
              if (closed && success && ledger.get(id) === draft) {
                ledger.delete(id)
                updateLedger()
              }
              if (!updated) {
                feedback.hidden = false
                feedback.textContent = text+' 草稿已保留。重新核对后可再次对照。'
                if (closed) shortcuts(draft)
                else status.focus()
              }
            }
          })
        }

        function render() {
          const s = session
          if (!s) return
          const active = current()
          const can = editable()
          const loaded = ledger.has(s.id)
          const waiting = s.waiting && active
          const pending = keys.filter(k=>edited(s.rows[k]) && !s.rows[k].confirmed)
          const checked = keys.filter(k=>s.rows[k].confirmed)
          const state = !active ? '样片已关闭，原选择仅供复核。' : waiting ? '正在核对当前画面…' :
            s.prior ? '本段有未保存的核对，请选择是否带回。' : pending.length ? '草稿 · '+pending.length+' 项待确认。' :
            checked.length ? '已核对 '+checked.length+' 项，未保存。' : '四项待核。'
          const ref = s.prior ? summary(s.prior.rows) : ''
          const priorMotion = s.reference || s.prior?.reference
          const info = [ref,priorMotion && '此前抖动判断为「'+label('shake',priorMotion)+'」，请重新观察。'].filter(Boolean)
          const old = get('qualityRestoreNote')
          old.hidden = !info.length
          old.textContent = info.length ? '原选择 · '+info.join(' ') : ''
          get('qualityStatus').textContent = state+' '+access()
          scope.textContent = loaded ? '拍摄质量仅按本段人工核对。'+state : '拍摄质量尚未检查。请按样片逐项核对。'
          get('sourceNote').textContent = access()
          get('qualityReturn').disabled = !active
          restore.hidden = !s.prior || !active
          restore.disabled = !!waiting
          skipMotion.hidden = !s.reference || !active || previous.readOnly
          skipMotion.disabled = !can
          discard.hidden = !loaded
          motion.disabled = !can || !s.continuous
          get('qualityMotionHint').textContent = !active ? '重开同一段样片后再观察。' : !s.continuous ?
            '请保持画面可见并连续播放。静帧不能判断抖动。' : '请确认看到了连续动作。无法判断时保留待核。'
          for (const {key,radios,undo,result,withdraw} of groups) {
            const row = s.rows[key]
            for (const radio of radios) {
              radio.checked = !row.withdrawn && radio.value === row.value
              radio.disabled = !can || key === 'shake' && radio.value !== 'unknown' && !observed()
            }
            const last = s.history[key].at(-1)
            undo.disabled = !can || !last || key === 'shake' && known(last.row) && !observed()
            withdraw.hidden = previous.readOnly
            withdraw.disabled = !can || row.withdrawn
            withdraw.setAttribute('aria-pressed',String(row.withdrawn))
            result.textContent = (row.withdrawn ? '撤回 · ' : '')+
              (row.confirmed ? '已核对' : edited(row) ? '待确认' : '待核')
          }
          get('qualitySummary').textContent = summary(s.rows)
          const needs = keys.filter(k=>s.rows[k].value === 'adjust')
          get('qualityAdvice').textContent = needs.length ?
            needs.map(k=>titles[k]).join('、')+'需调整。建议移到端线中点后方，抬高并固定机位，避开逆光和遮挡后重拍。无法重拍时可只回看清晰片段或记笔记。' :
            '按这一段实际画面判断。远端无人经过或看不清时，可以保留待核。'
          confirm.disabled = !can || !pending.length
          preview.hidden = previous.readOnly
          preview.disabled = !canPreview()
          get('qualityGuide').textContent = previous.readOnly ? '只核对能判断的项目。退出后不保留本窗草稿。' :
            '选择“待核”会沿用已有判断。要改回待核，请点“撤回原判断”。'
          get('qualityPreviewNote').textContent = previous.readOnly ? '' : review.pending() ?
            '上次核对待查证。请先在录像库查证。' : s.reference ?
            '请重新判断抖动，或选择“本次不改抖动”。' :
            '查看保存内容会关闭样片，保留草稿。在对照窗口中确认后才写入档案。'
        }

        // Only after the matching, validated native frame lookup.
        function frame() {
          if (current()) {
            if (session.waiting) { session.waiting = false; render() }
            return
          }
          const {fingerprint, archive, stream, seq} = inspected
          const id = [archive,fingerprint,stream,job.first,job.begin,job.stop,job.frames].join('/')
          const descriptor = {archive,fingerprint,stream,interval:interval.textContent,position:job.input}
          session = {id,seq:job.seq,inspection:seq,active:true,descriptor,prior:ledger.get(id),
            history:perKey(()=>[]),rows:perKey(blank),reference:null,continuous:false,last:null}
          get('qualityContext').textContent = get('sourceName').textContent+' · '+get('sourceDigest').textContent
          get('qualityInterval').textContent = descriptor.interval
          motion.checked = false
          root.hidden = false
          expand(false)
          render()
        }

        function expand(value) {
          body.hidden = !value
          toggle.setAttribute('aria-expanded',String(value))
          toggle.textContent = value ? '收起核对' : '核对拍摄'
        }

        function reset() {
          if (leave.open) leave.close()
          question = null
          session = null
          feedback.hidden = true
          feedback.textContent = ''
          motion.checked = false
          root.hidden = body.hidden = saved.hidden = true
          saved.replaceChildren()
          for (const id of ['Context','Interval','RestoreNote','Summary','Status','Advice']) {
            get('quality'+id).textContent = ''
          }
          scope.textContent = '拍摄质量尚未检查。样片仅供查看。'
        }

        function freeze() {
          if (!session || !session.active) return
          if (!ledger.has(session.id)) { reset(); return }
          session.active = session.continuous = motion.checked = false
          session.last = null
          render()
        }

        function seeking() {
          if (!current()) return
          session.last = null
          session.waiting = true
          render()
        }

        function visible(video) {
          if (document.hidden || !document.hasFocus() || video.error || video.readyState < 2 ||
              video.seeking || !video.isConnected || leave.open) return false
          const r = video.getBoundingClientRect()
          if (r.width < 1 || r.height < 1) return false
          // Check actual hit targets, including scroll clipping and overlays.
          return [[.5,.5],[.06,.06],[.94,.06],[.06,.94],[.94,.94]].every(([x,y])=>
            document.elementFromPoint(r.left+x*r.width,r.top+y*r.height) === video)
        }

        function interrupt() {
          if (session) session.last = null
        }

        function playing(video) {
          interrupt()
          if (!current() || session.continuous || session.waiting || job.seeking || video.ended) return
          if (job.shown != null && pts.dataset.ticks === String(job.shown) && visible(video)) session.last = job.shown
        }

        function observeFrame(video,ticks) {
          if (!current() || session.continuous || session.waiting || job.frames < 2) return
          if (video.paused || video.ended || !visible(video)) { interrupt(); return }
          if (session.last != null && ticks > session.last) {
            session.continuous = true
            render()
          }
          session.last = ticks
        }

        function change(key,value,withdrawn = false) {
          if (!editable() || !['unknown','good','adjust'].includes(value)) return
          if (key === 'shake' && value !== 'unknown' && !observed()) return
          const row = session.rows[key]
          if (row.value === value && row.withdrawn === withdrawn && !(key === 'shake' && session.reference)) return
          // Replacing an old motion reference is itself reversible. Retain
          // it alongside that row only, never as current viewing evidence.
          session.history[key].push({row,reference:key === 'shake' ? session.reference : null})
          session.rows[key] = {value,withdrawn,confirmed:false}
          if (key === 'shake') session.reference = null
          record()
        }

        function ask(done) {
          if (review.busy()) return true
          if (!session || !ledger.has(session.id)) return false
          if (leave.open) return true
          if (current() && !job.video.paused) job.video.pause()
          question = {done,origin:document.activeElement,id:session.id}
          get('qualityLeaveText').textContent = session.descriptor.interval+
            (done ? ' 的人工核对未保存。可保留在本窗口，回到列表后再打开同一段录像。' :
              ' 的人工核对未保存。放弃后无法恢复本段选择。')
          get('qualityKeep').hidden = !done
          leave.showModal()
          get('qualityStay').focus()
          return true
        }

        function resolve(action) {
          if (!leave.open || !question || question.id !== session?.id) return
          const {done,origin} = question
          question = null
          leave.close()
          if (action === 'drop') {
            ledger.delete(session.id)
            updateLedger()
            if (current()) {
              session.rows = perKey(blank)
              session.history = perKey(()=>[])
              session.reference = session.prior = null
              motion.checked = false
            } else reset()
          }
          if (done && action !== 'stay') { done(); return }
          render()
          shortcuts()
          if (origin?.isConnected && !origin.disabled && origin.getClientRects().length) origin.focus()
          else (root.hidden ? open : toggle).focus()
        }

        for (const {key,radios,undo,withdraw} of groups) {
          withdraw.addEventListener('click',()=>{
            if (!previous.readOnly && !withdraw.disabled) change(key,'unknown',true)
          })
          for (const radio of radios) radio.addEventListener('change',()=>{
            if (radio.checked && !radio.disabled) change(key,radio.value)
          })
          undo.addEventListener('click',()=>{
            if (!editable() || !session.history[key].length) return
            const prior = session.history[key].at(-1)
            if (key === 'shake' && known(prior.row) && !observed()) return
            session.history[key].pop()
            session.rows[key] = prior.row
            if (key === 'shake') session.reference = prior.reference
            record()
          })
        }
        motion.addEventListener('change',()=>{
          if (!editable() || !session.continuous) { motion.checked = false; return }
          if (!motion.checked && known(session.rows.shake)) {
            session.reference = session.rows.shake.value
            session.rows.shake = blank()
            session.history.shake = []
            record()
          } else render()
        })
        confirm.addEventListener('click',()=>{
          if (!editable()) return
          for (const key of keys) {
            const row = session.rows[key]
            if (edited(row) && (key !== 'shake' || !known(row) || observed())) row.confirmed = true
          }
          record()
        })
        preview.addEventListener('click',compare)
        skipMotion.addEventListener('click',()=>{
          if (session?.reference) change('shake','unknown')
        })
        restore.addEventListener('click',()=>{
          if (!current() || session.waiting || !session.prior || leave.open || body.hidden) return
          const {rows,reference} = session.prior
          session.rows = perKey(k=>k === 'shake' && known(rows[k]) ? blank() : {...rows[k],confirmed:false})
          session.reference = known(rows.shake) ? rows.shake.value : reference
          session.prior = null
          record()
        })
        toggle.addEventListener('click',()=>{
          if (!session || leave.open) return
          expand(body.hidden)
          render()
          if (!body.hidden) toggle.scrollIntoView({block:'start'})
        })
        get('qualityReturn').addEventListener('click',()=>{
          if (!current() || leave.open) return
          expand(false)
          render()
          play.focus({preventScroll:true})
          player.scrollIntoView({block:'center'})
        })
        discard.addEventListener('click',()=>ask(null))
        get('qualityStay').addEventListener('click',()=>resolve('stay'))
        get('qualityKeep').addEventListener('click',()=>resolve('keep'))
        get('qualityDrop').addEventListener('click',()=>resolve('drop'))
        leave.addEventListener('cancel',event=>{ event.preventDefault(); resolve('stay') })
        document.addEventListener('scroll',()=>{
          if (session?.last != null && !session.continuous && current() && !visible(job.video)) interrupt()
        },true)
        window.addEventListener('blur',interrupt)
        updateLedger()
        return {frame,playing,observeFrame,seeking,interrupt,freeze,reset,shortcuts,ask,takeDraft}
      }

      const quality = qualityTools()

      function message(text, error = false) {
        status.dataset.error = String(error)
        if (status.textContent !== text) status.textContent = text
      }

      function show(state, text) {
        panel.dataset.state = state
        picker.hidden = !!job || !inspected || inspected.invalid
        close.hidden = !job
        close.disabled = state === 'closing'
        close.textContent = state === 'closing' ? '正在关闭' :
          state === 'preparing' || state === 'loading' ? '取消' : '关闭样片'
        player.hidden = !job?.video
        play.disabled = seek.disabled = state !== 'ready'
        open.textContent = state === 'failed' ? '重新生成' : '生成样片'
        message(text, state === 'failed')
      }

      function bind({seq,stream,frames,durationMs,rev,fingerprint}) {
        inspected = {seq,stream,frames,durationMs,rev,fingerprint,archive:previous.archive}
        quality.shortcuts()
        start.value = '0'
        start.removeAttribute('aria-invalid')
        panel.hidden = false
        show('idle','可从任意位置查看，起点可精确到毫秒。')
      }

      function clearFrame() {
        pts.textContent = ''
        delete pts.dataset.ticks
        delete pts.dataset.stream
        pts.parentElement.hidden = true
      }

      function clear(current) {
        quality.freeze()
        clearTimeout(current.timer)
        const video = current.video
        current.video = null
        current.pending = null
        if (video) {
          if (current.callback != null) video.cancelVideoFrameCallback(current.callback)
          video.pause()
          video.removeAttribute('src')
          video.load()
          video.remove()
          // Chromium can retain currentSrc on a detached, empty player.
          // Select a trackless object once, then drop it after selection.
          if (video.currentSrc) {
            const empty = new MediaStream()
            const forget = ()=>{
              if (video.srcObject !== empty) return
              video.srcObject = null
              video.load()
            }
            video.addEventListener('loadstart',forget,{once:true})
            video.srcObject = empty
            setTimeout(forget,250)
          }
        }
        clearFrame()
        play.textContent = '播放'
        interval.textContent = time.textContent = ''
        seek.max = seek.value = '0'
        seek.removeAttribute('aria-valuetext')
      }

      function finish(hint) {
        const restore = panel.contains(document.activeElement)
        clear(job)
        job = null
        if (['archive','stale','changed','conflict','malformed'].includes(hint)) {
          invalidate()
          inspected.invalid = true
        }
        if (hint === 'cancelled') hint = ''
        if (hint) show('failed',guidance[hint] || hints[hint])
        else show('idle','样片已关闭，可调整起点再次生成。')
        quality.shortcuts()
        if (restore) (picker.hidden ? status : open).focus()
      }

      function arm(current, delay) {
        clearTimeout(current.timer)
        current.timer = setTimeout(()=>{
          if (current !== job) return
          if (current.closing) finish('archive')
          else release('timeout')
        },delay)
      }

      function send(command) {
        try { bridge.postMessage(command) }
        catch { finish('archive') }
      }

      function release(hint = '') {
        if (!job || job.closing) return
        job.closing = true
        job.problem = hint
        clear(job)
        show('closing','正在释放样片…')
        status.focus()
        arm(job,20000)
        send('library.release:' + job.seq)
      }

      function reset(revoked = false) {
        if (!inspected) return
        const current = job
        job = null
        if (current) {
          clear(current)
          if (!current.closing) {
            try { bridge.postMessage('library.release:' + current.seq) } catch { invalidate() }
          }
        }
        if (!revoked) {
          try { bridge.postMessage('library.dismiss:' + inspected.seq) } catch { invalidate() }
        }
        quality.reset()
        inspected = null
        panel.hidden = player.hidden = true
        status.textContent = start.value = ''
      }

      function begin(last) {
        if (review.busy() || job || !inspected || inspected.invalid || stage !== 'source' || !get('sourceDialog').open) return
        let position = 'end'
        if (!last) {
          const parts = /^([0-9]{1,13})(?:\.([0-9]{1,3}))?$/.exec(start.value.trim())
          const ms = parts && Number(parts[1] + (parts[2] || '').padEnd(3,'0'))
          if (!nonnegative(ms) || ms > inspected.durationMs) {
            start.setAttribute('aria-invalid','true')
            message('请输入时长范围内的秒数，小数不超过三位。',true)
            start.focus()
            return
          }
          position = String(ms)
        }
        start.removeAttribute('aria-invalid')
        const seq = nextSequence()
        if (!seq) {
          invalidate()
          inspected.invalid = true
          show('failed',guidance.malformed)
          return
        }
        quality.reset()
        job = {seq,position,serial:0,epoch:0,input:last ? 'end' : start.value.trim()}
        show('preparing','正在核对录像并生成样片…')
        close.focus()
        arm(job,120000)
        send('library.sample:' + seq + ':' + inspected.seq + ':' + position)
      }

      function validReady(data) {
        if (!matches(data,[...baseKeys,'url','startTicks','stopTicks','firstPts','stream','frames']) ||
            typeof data.url !== 'string' || !/^https:\/\/studio\.invalid\/sample\/[0-9a-f]{32}\.mp4$/.test(data.url) ||
            data.stream !== inspected.stream || !nonnegative(data.frames) ||
            data.frames < 1 || data.frames > inspected.frames || !decimal(data.startTicks) ||
            !decimal(data.stopTicks) || !decimal(data.firstPts,true)) return false
        const begin = BigInt(data.startTicks), stop = BigInt(data.stopTicks)
        const width = stop - begin
        const first = BigInt(data.firstPts)
        const duration = BigInt(inspected.durationMs)
        if (width < BigInt(data.frames) || width > 600000n || stop / 60n > duration ||
            width < 600000n && stop / 60n !== duration ||
            first - begin < -limit || first + width > limit) return false
        // A single held frame can outlast the ten-second sample cap.
        const held = data.frames === 1 && width === 600000n
        if (job.position === 'end') return data.frames === 1 && (stop / 60n === duration || held)
        const requested = BigInt(job.position) * 60n
        return begin <= requested && (requested < stop || held || requested === stop && stop / 60n === duration)
      }

      function validFrame(data) {
        if (!matches(data,[...baseKeys,'serial','ticks','stream','pts']) ||
            data.serial !== job.serial || data.ticks !== job.pending || !nonnegative(data.ticks) ||
            data.stream !== inspected.stream || !decimal(data.pts,true)) return false
        const offset = BigInt(data.pts) - job.first
        const at = Math.min(Math.floor(data.ticks/2),job.length/2-1)
        return offset >= 0n && offset <= BigInt(at) &&
          (job.frames > 1 || offset === 0n) &&
          offset >= BigInt(job.frames - (job.length/2 - at))
      }

      function updateTime(ticks) {
        const seconds = value=>(value/rate).toFixed(3)
        time.textContent = seconds(ticks) + ' / ' + seconds(job.length)
        seek.value = String(ticks)
        seek.setAttribute('aria-valuetext',seconds(ticks) + ' 秒，共 ' + seconds(job.length) + ' 秒')
      }

      function requestFrame(current, force) {
        const ticks = current.shown
        if (ticks == null || current.seeking || current.closing || job !== current) return
        const now = performance.now()
        if (!force && now - current.last < 270) return
        current.last = now
        current.pending = ticks
        send('library.frame:' + current.seq + ':' + ++current.serial + ':' + ticks)
      }

      function observe(current) {
        const {video,epoch} = current
        current.callback = video.requestVideoFrameCallback((now,frame)=>{
          if (job !== current || current.video !== video || epoch !== current.epoch) return
          const ticks = Math.round(frame.mediaTime*rate)
          if (!nonnegative(ticks) || ticks > current.length) return release('malformed')
          observe(current)
          // Do not display an old frame label while the next lookup is throttled.
          if (ticks !== current.shown) clearFrame()
          if (current.target != null && video.paused && ticks > current.target) {
            current.shown = null
            return
          }
          current.shown = ticks
          if (current.seeking || video.seeking) return
          quality.observeFrame(video,ticks)
          // A displayed frame can span several keyboard steps. Keep the seek
          // target for the slider, but look up the frame's actual timestamp.
          updateTime(video.paused && current.target != null ? current.target : ticks)
          requestFrame(current,video.paused)
        })
      }

      function seekTo(ticks) {
        const current = job
        const video = current?.video
        if (!video || seek.disabled || !nonnegative(ticks) || ticks > current.length) return
        if (current.target === ticks && (current.seeking || video.paused)) return
        // Reassigning the paused position may emit seeked without presenting
        // another frame. Keep the confirmed frame and its pending lookup.
        if (video.paused && !current.seeking && !video.seeking && current.shown != null &&
            Math.round(video.currentTime * rate) === ticks) {
          current.target = ticks
          updateTime(ticks)
          message('已暂停')
          return
        }
        quality.seeking()
        current.epoch++
        current.pending = current.shown = null
        current.seeking = true
        current.target = ticks
        video.cancelVideoFrameCallback(current.callback)
        video.pause()
        clearFrame()
        updateTime(ticks)
        message('正在定位画面…')
        arm(current,15000)
        try {
          video.currentTime = Math.min(ticks,current.length-1) / rate
          observe(current)
        } catch { release('playback') }
      }

      function attach(data) {
        const current = job
        const video = document.createElement('video')
        if (!video.requestVideoFrameCallback || !video.cancelVideoFrameCallback) return release('playback')
        current.video = video
        current.first = BigInt(data.firstPts)
        current.frames = data.frames
        const begin = BigInt(data.startTicks), stop = BigInt(data.stopTicks)
        current.begin = begin
        current.stop = stop
        current.length = Number(stop - begin)*2
        const label = n=>n === 0n ? '00:00:00.000' : durationText(Number(n/60n))
        interval.textContent = label(begin) + ' – ' + label(stop) + ' · ' + data.frames + ' 帧' +
          (current.position === 'end' ? ' · 末帧' : current.length < 10*rate ? ' · 片尾不足 10 秒' : '')
        seek.max = String(current.length)
        updateTime(0)
        video.id = 'sampleVideo'
        video.preload = 'auto'
        video.playsInline = true
        video.disablePictureInPicture = true
        video.disableRemotePlayback = true
        video.setAttribute('aria-label','当前录像的动态样片')
        video.addEventListener('contextmenu',e=>e.preventDefault())
        const active = ()=>job === current && current.video === video
        video.addEventListener('error',()=>{ if (active()) release('playback') })
        video.addEventListener('play',()=>{
          if (!active()) return
          quality.playing(video)
          current.target = null
          play.textContent = '暂停'
          message('正在播放')
        })
        video.addEventListener('seeking',()=>{ if (active()) quality.interrupt() })
        video.addEventListener('pause',()=>{
          if (!active()) return
          quality.interrupt()
          play.textContent = '播放'
          if (current.seeking) return
          message('已暂停')
          requestFrame(current,true)
        })
        video.addEventListener('ended',()=>{
          if (!active() || current.seeking || current.target != null) return
          play.textContent = '重播'
          updateTime(current.length)
          message('播放结束')
          requestFrame(current,true)
        })
        video.addEventListener('seeked',()=>{
          if (!active() || !current.seeking || video.seeking) return
          current.seeking = false
          if (current.shown != null) requestFrame(current,true)
        })
        get('sampleStage').append(video)
        show('loading','正在读取首帧…')
        arm(current,20000)
        observe(current)
        video.src = data.url
      }

      function receive(data) {
        if (!job || data.seq !== job.seq) return
        if (data.state === 'closed' && matches(data,baseKeys)) {
          job.verifiedClose = true
          return finish(job.problem)
        }
        if (data.state === 'failed' && matches(data,[...baseKeys,'hint']) &&
            typeof data.hint === 'string' && (Object.hasOwn(hints,data.hint) || Object.hasOwn(guidance,data.hint)))
          return finish(data.hint)
        if (job.closing) return
        if (!job.video && data.state === 'preparing' && matches(data,baseKeys)) return
        if (!job.video && data.state === 'ready' && validReady(data)) return attach(data)
        if (job.video && data.state === 'frame') {
          if (nonnegative(data.serial) && data.serial > 0 &&
              (data.serial < job.serial || data.serial === job.serial && job.pending == null)) return
          if (!validFrame(data)) return release('malformed')
          job.pending = null
          if (job.shown !== data.ticks || job.seeking) return
          clearTimeout(job.timer)
          pts.textContent = data.pts
          pts.dataset.stream = String(data.stream)
          pts.dataset.ticks = String(data.ticks)
          pts.parentElement.hidden = false
          quality.frame()
          if (play.disabled) {
            show('ready','已核对原帧。暂停 30 秒后样片自动关闭。')
            play.focus({preventScroll:true})
            player.scrollIntoView({block:'nearest'})
          } else if (job.video.paused && (!job.video.ended || job.target != null)) message('已暂停')
          return
        }
        release('malformed')
      }

      open.addEventListener('click',()=>begin(false))
      end.addEventListener('click',()=>begin(true))
      start.addEventListener('keydown',event=>{
        if (event.key === 'Enter' && !event.isComposing) { event.preventDefault(); begin(false) }
      })
      close.addEventListener('click',()=>release())
      play.addEventListener('click',async()=>{
        const current = job
        const video = current?.video
        if (play.disabled || !video || current.seeking) return
        if (!video.paused) { video.pause(); return }
        try { await video.play() }
        catch (error) {
          if (job === current && current.video === video && error.name !== 'AbortError') release('playback')
        }
      })
      // Keep one-tick precision for pointer input, but use an audible, visible
      // 100 ms keyboard step. Page keys move by one second.
      seek.addEventListener('keydown',event=>{
        if (seek.disabled || !job || event.altKey || event.ctrlKey || event.metaKey) return
        const value = seek.valueAsNumber
        const jump = rate / 10
        const positions = {
          ArrowRight:value+jump, ArrowUp:value+jump, ArrowLeft:value-jump, ArrowDown:value-jump,
          PageDown:value-rate, PageUp:value+rate, Home:0, End:job.length
        }
        if (Object.hasOwn(positions,event.key)) {
          event.preventDefault()
          seekTo(Math.max(0,Math.min(job.length,positions[event.key])))
        }
      })
      document.addEventListener('visibilitychange',()=>{ if (document.hidden) release() })
      seek.addEventListener('input',()=>seekTo(seek.valueAsNumber))
      seek.addEventListener('change',()=>seekTo(seek.valueAsNumber))
      window.addEventListener('pagehide',()=>{ review.stop(); reset() })
      return {bind,receive,reset,ask:quality.ask,takeDraft:quality.takeDraft}
    }

    // Keep playback metadata separate from an original-file verification or
    // a relink. Only one of these can hold the current row at a time.
    function sourceTools(nextSequence, invalidate, relinked) {
      const box = get('sourceDialog')
      const back = get('sourceBack')
      const verify = get('sourceVerify')
      const locate = get('sourceLocate')
      const confirm = get('sourceConfirm')
      const stop = get('sourceStop')
      const report = get('sourceReport')
      const meter = get('sourceProgress')
      const result = get('inspectResult')
      const retry = get('inspectRetry')
      const sample = sampleTools(nextSequence,invalidate)
      const guidance = {
        origin:'本机位置记录不可用', missing:'找不到原片', changed:'文件内容或大小不一致',
        denied:'无法访问文件', busy:'文件或档案正忙', stale:'档案已有更新',
        conflict:'记录冲突', expired:'本次选择已过期', timeout:'核验超时',
        invalid:'操作未完成', malformed:'回复无效', archive:'无法核实结果',
        space:'磁盘空间不足', partial:'未能完整读出原片'
      }
      const stages = {...phases,hash:'正在核对内容指纹',commit:'正在保存关联'}
      const cancelLabels = {
        inspect:'取消检查', verify:'取消核对', relink:'取消关联',
        locate:'取消选片', selected:'取消选择', stopping:'正在取消'
      }
      let card = null
      let task = null
      let timer

      function show(status, note, tone = '') {
        report.dataset.tone = tone
        get('sourceStatus').textContent = status
        get('sourceNote').textContent = note
      }

      function mark(text, tone = '') {
        const badge = card.button.closest('li').querySelector('.source-state')
        badge.dataset.tone = tone
        badge.textContent = text
      }

      function actions(phase) {
        const ready = phase === 'ready'
        const selected = phase === 'selected'
        back.hidden = !ready && phase !== 'stale' && phase !== 'inspected'
        retry.hidden = !ready || !card.inspect
        verify.hidden = !ready || card.inspect
        locate.hidden = verify.hidden || previous.readOnly
        confirm.hidden = !selected
        get('sourceChoice').hidden = !selected && phase !== 'relink'
        if (get('sourceChoice').hidden) {
          get('sourceCandidate').textContent = get('sourceCandidateSize').textContent = ''
        }
        stop.hidden = !back.hidden
        stop.disabled = phase === 'stopping'
        stop.textContent = cancelLabels[phase] || ''
        get('sourceTransfer').hidden = !['verify','relink','inspect'].includes(phase)
        meter.removeAttribute('value')
        get('sourceBytes').textContent = ''
        box.querySelector('.panel-body').scrollTop = 0
        if (box.open) {
          report.focus()
          if (!get('sourceTransfer').hidden) get('sourceTransfer').scrollIntoView({block:'nearest'})
        }
      }

      function open(row, index, button, grant, inspect) {
        if (!grant || !inspect && row.mode !== 'reference') return
        card = {row,index,button,grant,inspect}
        controls('source')
        if (!inspect) panel.hidden = true
        get('sourceTitle').textContent = inspect ? '拍摄检查' : '核对原片'
        get('sourceMode').textContent = modeText(row.mode)
        get('sourceMode').className = 'method ' + row.mode
        get('inspectScope').hidden = !inspect
        if (inspect) box.setAttribute('aria-describedby','inspectScope')
        else box.removeAttribute('aria-describedby')
        meter.setAttribute('aria-label',inspect ? '主视频读取进度' : '核验进度')
        get('sourceFile').open = false
        get('sourceName').textContent = row.name
        get('sourceSize').textContent = bytes(row.size)
        get('sourceDigest').textContent = 'SHA-256  ' + row.fingerprint.slice(0,6) + '…' + row.fingerprint.slice(-6)
        if (!inspect) show('核对文件内容', '检查原位置的录像是否与导入时一致。' +
          (previous.readOnly ? '本窗口只读，不能修改关联。' : '原片移动后，可重新关联同一段录像。'))
        actions('ready')
        box.showModal()
        if (inspect) send('inspect')
      }

      function reset(revoked = false) {
        clearTimeout(timer)
        sample.reset(revoked)
        card = task = null
        if (box.open) {
          box.close()
          show('','')
          result.hidden = true
          for (const field of result.querySelectorAll('dd')) field.textContent = ''
          get('sourceCandidate').textContent = get('sourceCandidateSize').textContent = ''
          get('sourceDigest').textContent = get('sourceName').textContent = get('sourceSize').textContent = ''
        }
      }

      function inspected(data) {
        const {width,height,rotation} = data
        const swap = rotation === '90' || rotation === '270'
        const unknown = rotation === 'unknown'
        get('inspectDuration').textContent = durationText(data.durationMs)
        get('inspectCodec').textContent = data.codec === 'hevc' ? 'HEVC' : 'H.264'
        get('inspectFrames').textContent = String(data.frames)
        get('inspectSizeLabel').textContent = unknown ? '编码尺寸' : '显示尺寸'
        get('inspectSize').textContent = (swap ? [height,width] : [width,height]).join(' × ')
        get('inspectRotation').textContent = unknown ? '方向待核' :
          rotation === '0' ? '无旋转（0°）' : '逆时针 ' + rotation + '°'
        result.hidden = false
        show('已读取主视频','仅显示本次读取结果，关闭后清除。','ok')
        sample.bind(data)
        actions('inspected')
      }

      function inspectionError(reason, stale) {
        if (reason === 'cancelled') {
          show('已取消','录像和资料均保留。')
        } else {
          const messages = {
            format:'无法核实主视频或帧时间，请检查录像是否完整。',
            tool:hints.tool, busy:'文件或档案正忙，请稍后重试。', denied:'请检查本机文件和档案的读取权限。'
          }
          let message = messages[reason] || guidance[reason] || '请检查录像后重试。'
          if (stale) message += '。请关闭并刷新录像库后重试。'
          else if (['missing','changed','origin'].includes(reason)) {
            if (card.row.mode === 'reference') mark('待核对','error')
            message = card.row.mode === 'managed' ? '托管副本缺失或内容不一致，请检查本机档案。' :
              message + '。请' + (previous.readOnly ? '在可写窗口' : '') + '核对原片，必要时重新关联。'
          }
          show('无法确认主视频时长',message,'error')
        }
        actions(stale ? 'stale' : 'ready')
      }

      function finish(reason, data) {
        clearTimeout(timer)
        task = null
        const stale = ['malformed','archive','stale','conflict','timeout'].includes(reason) ||
          card.inspect && reason === 'expired'
        if (stale) invalidate()
        if (card.inspect) return reason === 'inspected' ? inspected(data) : inspectionError(reason, stale)
        if (reason === 'verified') {
          mark('本次一致','ok')
          show('本次核对一致','原片内容与导入时相同。此结果仅代表本次检查。','ok')
        } else if (reason === 'cancelled') {
          mark('未核对')
          show('已取消','原记录与手填资料均保留。')
        } else {
          const messages = {
            busy:'请稍后再试。', space:'请腾出磁盘空间后再试。',
            invalid:'请检查文件和操作后重试。', partial:'请检查文件是否完整，稍后再试。'
          }
          let message = messages[reason] || hints[reason]
          if (stale) message = '请关闭并刷新录像库，核实后再试。'
          else if (['changed','origin','missing'].includes(reason)) {
            message = '原记录保留。' + (previous.readOnly ? '请在可写窗口重新关联。' : '可重新关联同一段原片。')
          }
          mark('待核对','error')
          show(guidance[reason] || '核对未完成',message,'error')
        }
        actions(stale ? 'stale' : 'ready')
      }

      function arm() {
        clearTimeout(timer)
        timer = setTimeout(()=>abort('timeout'),20000)
      }

      function abort(reason) {
        if (!task) return
        if (task.stopping) {
          if (reason === 'timeout') finish('timeout')
          return
        }
        task.stopping = true
        task.problem = reason
        const status = reason === 'timeout' && card.inspect ? '读取超时，正在取消' :
          reason ? '等待核实结果' : '正在取消'
        show(status,'正在等待本机确认，请稍候。')
        actions('stopping')
        arm()
        try { bridge.postMessage('library.stop:' + task.id) }
        catch { finish('archive') }
      }

      function send(op) {
        if (!card || stage !== 'source' || !card.grant || card.inspect !== (op === 'inspect')) return
        if (op === 'inspect' ? retry.hidden : verify.hidden && op !== 'relink') return
        if (previous.readOnly && !['inspect','verify'].includes(op)) return
        if (op === 'relink' ? !task?.selected || task.stopping : task) return
        const id = nextSequence()
        if (!id) return task ? abort('malformed') : finish('malformed')
        const binding = op === 'relink' ? task.id : card.grant + ':' + card.index
        task = {op,id}
        // BUG-163: a prior positive badge may no longer be true on a fresh read.
        if (card.row.mode === 'reference') mark('未核对')
        if (op === 'locate') show('请选择本机原片','在文件选择器中选取移动后的录像。')
        else {
          if (card.inspect) show('正在读取主视频','将核对录像内容并读取帧时间，请稍候…')
          else show(op === 'verify' ? '正在核对原片' : '正在核验所选文件','请稍候…')
          arm()
        }
        actions(op)
        try { bridge.postMessage('library.'+op+':'+id+':'+binding) }
        catch { finish('archive') }
      }

      function progressOf(data) {
        const {phase,done,total} = data
        if (!matches(data,['type','seq','state','phase','done','total']) ||
            !nonnegative(done) || !nonnegative(total) || done > total ||
            !['waiting','hash','probe','retry','commit'].includes(phase) ||
            (task.op === 'verify' && !['waiting','hash'].includes(phase)) ||
            (task.op === 'inspect' && !['waiting','hash','probe'].includes(phase)) ||
            (phase === 'hash' ? total !== card.row.size : total !== 0)) return abort('malformed')
        if (task.stopping) return
        arm()
        if (task.phase !== phase) {
          task.phase = phase
          if (card.inspect && phase === 'probe') show('正在读取主视频时长','正在核对帧时间和显示方向。')
          else show(stages[phase],phase === 'hash' ? '完整读完并核对内容后才会确认。' : '请稍候…')
        }
        if (total) {
          meter.max = total
          meter.value = done
          get('sourceBytes').textContent = bytes(done) + ' / ' + bytes(total)
        } else {
          meter.removeAttribute('value')
          get('sourceBytes').textContent = ''
        }
      }

      function receive(data) {
        if (stage === 'source' && data.type === 'sample') return sample.receive(data)
        if (stage !== 'source' || !task || data.seq !== task.id) return
        const row = card.row
        if (data.state === 'cancelled' && matches(data,['type','seq','state']))
          return finish(task.problem || 'cancelled')
        const allowOrigin = row.mode === 'reference' && ['inspect','verify'].includes(task.op)
        if (data.state === 'failed' && matches(data,['type','seq','state','hint']) &&
            typeof data.hint === 'string' && (allowOrigin && data.hint === 'origin' || Object.hasOwn(hints,data.hint)))
          return finish(task.problem || data.hint)
        if (task.op === 'locate') {
          if (task.stopping) return
          if (task.selected || data.state !== 'selected' || !matches(data,['type','seq','state','name','size','fingerprint']) ||
              !validName(data.name) || data.size !== row.size || data.fingerprint !== row.fingerprint)
            return abort('malformed')
          task.selected = true
          get('sourceCandidate').textContent = data.name
          get('sourceCandidateSize').textContent = bytes(data.size)
          get('sourceChosen').open = get('sourceFile').open = false
          show('确认重新关联？','5 分钟内确认。仅在内容完全一致后更新位置，不复制文件，不合并其他录像。')
          actions('selected')
          return
        }
        if (data.state === 'running') return progressOf(data)
        if (task.op === 'inspect') {
          // A late completion must never publish a result after Stop, even if
          // the host had already finished reading when the user cancelled.
          if (task.stopping) return finish(task.problem || 'cancelled')
          return finish(validInspection(data,row) ? 'inspected' : 'malformed',data)
        }
        const writing = task.op === 'relink'
        if (!matches(data,['type','seq','state','fingerprint','rev','recordings']) ||
            data.state !== (writing ? 'relinked' : 'verified') || data.fingerprint !== row.fingerprint ||
            data.recordings !== previous.recordings || data.rev !== previous.rev + Number(writing) ||
            !nonnegative(data.rev) || data.rev >= 1e12) return finish('malformed')
        if (writing) {
          reset()
          previous = {...previous,rev:data.rev}
          relinked()
        } else finish(task.problem || 'verified')
      }

      function close() {
        if (task) { abort(); return }
        if (!card) return
        const exit = ()=>{
          const button = card.button
          reset()
          controls('idle')
          reveal(button)
        }
        if (!sample.ask(exit)) exit()
      }

      verify.addEventListener('click',()=>send('verify'))
      retry.addEventListener('click',()=>send('inspect'))
      locate.addEventListener('click',()=>send('locate'))
      confirm.addEventListener('click',()=>send('relink'))
      stop.addEventListener('click',()=>abort())
      back.addEventListener('click',close)
      box.addEventListener('cancel',event=>{ event.preventDefault(); close() })
      return {open,reset,receive,takeDraft:sample.takeDraft}
    }

    // History reads have their own page binding. Neither a draft nor a media
    // lease is an input, and closing this dialog cannot publish a revision.
    function historyTools(nextSequence, invalidate) {
      const box = get('historyDialog')
      const body = box.querySelector('.panel-body')
      const status = get('historyStatus')
      const feedback = get('historyReview')
      const rows = get('historyRows')
      const newer = get('historyNewer')
      const older = get('historyOlder')
      const all = get('historyAll')
      const fields = Object.keys(qualityTitles)
      const same = (a,b)=>clipKeys.every(key=>a[key] === b[key])
      let card = null
      let page = null
      let pendingRead = null
      let timer

      function validRow(row) {
        if (!matches(row,['clip','version','previous','restore','answers','origins','observed',
            'cameraVersion','courtVersion']) || !validClip(row.clip) ||
            row.cameraVersion !== null || row.courtVersion !== null ||
            !matches(row.answers,fields) || !matches(row.origins,fields)) return false
        const {version,previous,restore,answers,origins} = row
        if (![version,previous,restore].every(n=>nonnegative(n) && n !== 1) || previous >= version ||
            restore && restore >= previous || row.observed !== (origins.shake === version) ||
            row.clip.frames === 1 && answers.shake !== 'unknown' ||
            (!previous || restore === 2) && fields.every(k=>answers[k] === 'unknown') ||
            !restore && fields.every(k=>origins[k] && origins[k] !== version)) return false
        return fields.every(k=>{
          const origin = origins[k]
          return ['unknown','good','adjust'].includes(answers[k]) && nonnegative(origin) && origin !== 1 &&
            (origin === 0) === (answers[k] === 'unknown') &&
            (restore ? origin <= restore : origin <= previous || origin === version)
        })
      }

      // Both the recording and filtered pages constrain off-page revisions.
      // A link fixes the clip, an inherited answer fixes one field, and a
      // restoration fixes all four. Keep the evidence local to this reply.
      function validLinks(view,full) {
        const facts = new Map()
        function claim(version,row,keys) {
          if (!version) return true
          if (!facts.has(version)) facts.set(version,{version,clip:row.clip,answers:{},origins:{}})
          const target = facts.get(version)
          if (!same(row.clip,target.clip)) return false
          if (version === row.version) {
            if (target.row && !sameRow(target.row,row)) return false
            target.row = row
          }
          for (const key of keys) {
            if (target.answers[key] !== undefined &&
                (target.answers[key] !== row.answers[key] || target.origins[key] !== row.origins[key])) return false
            target.answers[key] = row.answers[key]
            target.origins[key] = row.origins[key]
          }
          return true
        }
        for (const row of full ? [...full.rows,...view.rows] : view.rows) {
          if (!claim(row.version,row,fields) || !claim(row.previous,row,[]) ||
              !claim(row.restore,row,fields)) return false
          for (const k of fields) {
            const origin = row.origins[k]
            if (!origin || origin === row.version) continue
            if (!claim(origin,row,[k]) || !row.restore && !claim(row.previous,row,[k])) return false
          }
        }
        const latest = new Map()
        for (const fact of [...facts.values()].sort((a,b)=>a.version-b.version)) {
          const key = clipKeys.map(k=>fact.clip[k]).join('/')
          const prior = latest.get(key)
          if (fact.row && fact.row.previous !== (prior?.version ?? 0)) return false
          if (fact.row && prior?.row && fields.every(k=>fact.answers[k] === prior.answers[k])) return false
          // A fully withdrawn revision needs an earlier check, even when
          // the withdrawal itself is known only through a restoration.
          fact.needsEarlier = !prior && fields.every(k=>fact.answers[k] === 'unknown')
          latest.set(key,fact)
        }
        function space({offset,total,rows,clip},exclude) {
          let before = offset, after = total-offset-rows.length
          const visible = new Set(rows.map(row=>row.version))
          for (const fact of facts.values()) {
            if (clip && !same(clip,fact.clip) || exclude && same(exclude,fact.clip)) continue
            if (fact.needsEarlier) after--
            if (fact.version > rows[0].version) before--
            else if (fact.version < rows.at(-1).version) after--
            else if (!visible.has(fact.version)) return null
          }
          return before >= 0 && after >= 0 ? {before,after} : null
        }
        if (!space(view)) return false
        if (!full) return true
        if (!space(full)) return false
        return validFilter(view,full,space(full,view.clip))
      }

      function sameRow(a,b) {
        return a.version === b.version && same(a.clip,b.clip) && a.restore === b.restore &&
          a.previous === b.previous && a.observed === b.observed && fields.every(k=>
            a.answers[k] === b.answers[k] && a.origins[k] === b.origins[k])
      }

      // The matching rows on the original recording page must form a contiguous
      // subsequence of the filtered history. Bound its possible starting index
      // using both hidden page sizes, then pin it wherever the two pages overlap.
      function validFilter(data,full,available) {
        const segment = full.rows.filter(row=>same(row.clip,data.clip))
        if (!available || !segment.length) return false
        let low = Math.max(0,data.total-segment.length-available.after)
        let high = Math.min(available.before,data.total-segment.length)
        function pin(start) {
          low = Math.max(low,start)
          high = Math.min(high,start)
        }
        // Even without a visible intersection, an exact link across the
        // boundary fixes the position of the entire matching run.
        if (data.rows.at(-1).previous === segment[0].version) pin(data.offset+data.rows.length)
        if (segment.at(-1).previous === data.rows[0].version) pin(data.offset-segment.length)
        if (segment.at(-1).previous) high = Math.min(high,data.total-segment.length-1)
        else pin(data.total-segment.length)
        for (const [i,row] of data.rows.entries()) {
          const position = data.offset+i
          if (row.version > full.rows[0].version) low = Math.max(low,position+1)
          else if (row.version < full.rows.at(-1).version) high = Math.min(high,position-segment.length)
          else {
            const index = segment.findIndex(item=>item.version === row.version)
            if (index < 0) return false
            pin(position-index)
          }
          if (low > high) return false
        }
        return true
      }

      function validPage(data, task) {
        if (!matches(data,['type','seq','state','rev','fingerprint','supported','offset','total','clip','rows']) ||
            data.state !== 'found' || data.rev !== previous.rev || data.rev >= 1e12 ||
            data.fingerprint !== card.row.fingerprint || data.offset !== task.offset ||
            !nonnegative(data.total) || (data.total > 0 && data.total >= data.rev) ||
            typeof data.supported !== 'boolean' || (!data.supported && data.total !== 0) ||
            (task.total != null && data.total !== task.total) ||
            !Array.isArray(data.rows) || data.rows.length !== Math.min(pageSize,data.total-data.offset) ||
            (task.clip ? !validClip(data.clip) || !same(data.clip,task.clip) : data.clip !== null)) return false
        if (!data.rows.length) return task.op === 'history' && !data.total
        if (!data.rows.every((row,i)=>validRow(row) && (!task.clip || same(row.clip,task.clip)) &&
            row.version <= data.rev && (!i || row.version < data.rows[i-1].version))) return false
        if (task.op === 'all') return data.rows.every((row,i)=>sameRow(row,card.returnTo.page.rows[i]))
        const list = task.op === 'older' ? [...page.rows,...data.rows] :
          task.op === 'newer' ? [...data.rows,...page.rows] : data.rows
        const start = task.op === 'older' ? page.offset : data.offset
        const remaining = data.total-start-list.length
        if (list.at(-1).version < remaining+2 || list[0].version > data.rev-start ||
            list.some((row,i)=>i && list[i-1].version <= row.version)) return false
        if (data.clip && remaining && list.at(-1).previous < remaining+1) return false
        return validLinks({rows:list,offset:start,total:data.total,clip:data.clip},
          data.clip ? card.returnTo.page : null)
      }

      function entry(row, index) {
        const {version,clip,previous:priorVersion,restore,answers,origins} = row
        const item = document.createElement('li')
        const line = span('','history-line')
        line.append(span('修订 '+version,'historyVersion'))
        if (page.clip && !page.offset && !index) line.append(span('本段最新','history-latest'))
        line.append(span(priorVersion ? '前版 '+priorVersion : '本段首版','history-link'))
        if (restore) line.append(span('恢复自修订 '+restore,'history-link'))
        if (!page.clip) {
          const versions = document.createElement('button')
          versions.type = 'button'
          versions.className = 'secondary historyVersions'
          versions.textContent = '仅看此段'
          versions.setAttribute('aria-label','仅看此段 · 修订 '+version)
          versions.addEventListener('click',()=>{
            if (rows.contains(versions)) read('versions',index)
          })
          line.append(versions)
        }
        if (!previous.readOnly && !(page.clip && !page.offset && !index)) {
          const compare = document.createElement('button')
          compare.type = 'button'
          compare.className = 'secondary historyRestore'
          compare.textContent = '对照后恢复'
          compare.setAttribute('aria-label','对照后恢复修订 '+version)
          compare.setAttribute('aria-haspopup','dialog')
          compare.disabled = review.pending()
          compare.addEventListener('click',()=>{
            if (stage !== 'history' || pendingRead || !rows.contains(compare) || page?.rows[index] !== row) return
            review.start('restore',[page.seq,index],{
              finish(success,text,updated) {
                if (updated) return
                feedback.hidden = false
                feedback.textContent = text
                if (review.pending()) {
                  for (const button of rows.querySelectorAll('.historyRestore')) button.disabled = true
                  reveal(get('historyBack'))
                } else reveal(compare)
              }
            })
          })
          line.append(compare)
        }
        const clock = ticks=>ticks === '0' ? '00:00:00.000' : durationText(BigInt(ticks)/60n)
        const range = document.createElement('h3')
        range.textContent = clock(clip.startTicks)+' – '+clock(clip.stopTicks)+' · '+clip.frames+' 帧'
        const exact = document.createElement('p')
        exact.textContent = '主流 '+clip.stream+' · 刻度 '+clip.startTicks+' – '+clip.stopTicks+
          ' · 首帧 PTS '+clip.firstPts
        const checks = document.createElement('dl')
        const prior = page.rows.find(r=>r.version === priorVersion)
        for (const key of fields) {
          const group = document.createElement('div')
          const name = document.createElement('dt')
          name.textContent = qualityTitles[key]
          const result = document.createElement('dd')
          const answer = span(qualityLabel(key,answers[key]),'history-result')
          answer.dataset.answer = answers[key]
          result.append(answer)
          const origin = origins[key]
          // A zero origin also covers never-checked values and restored unknowns.
          if (origin) {
            const label = origin === version ? '当时确认 · 修订 ' : restore ? '来源修订 ' : '沿用修订 '
            result.append(span(label+origin,'history-origin'))
          } else if (!restore && prior?.origins[key]) {
            result.append(span('已撤回','history-origin'))
          } else if (!restore && priorVersion && !prior) {
            result.append(span('需对照前版','history-origin'))
          }
          group.append(name,result)
          checks.append(group)
        }
        item.append(line,range,exact,checks)
        return item
      }

      function clear() {
        rows.replaceChildren()
        delete rows.dataset.page
        feedback.hidden = true
        feedback.textContent = ''
        get('historyRange').textContent = ''
        get('historyUnits').hidden = newer.hidden = older.hidden = all.hidden = true
      }

      function fail(hint) {
        clearTimeout(timer)
        page = pendingRead = null
        invalidate()
        const notes = {
          busy:'档案正忙，请稍后再试。', timeout:'等候超时，请关闭后刷新录像库。',
          stale:'档案已有更新，请关闭后刷新录像库。', denied:'请检查档案读取权限。'
        }
        status.dataset.error = 'true'
        status.textContent = '无法读取核对历史。'+(notes[hint] || '请关闭后刷新录像库再试。')
      }

      function receive(data) {
        if (stage !== 'history' || !pendingRead || data.seq !== pendingRead.id) return
        clearTimeout(timer)
        if (data.state === 'failed' && matches(data,['type','seq','state','hint']) &&
            typeof data.hint === 'string' && Object.hasOwn(hints,data.hint)) return fail(data.hint)
        if (!validPage(data,pendingRead)) return fail('invalid')
        const back = pendingRead.op === 'all'
        pendingRead = null
        page = data
        if (!data.total) {
          status.textContent = data.supported ? '这段录像暂无已保存的核对记录。' :
            '此档案不支持保存拍摄核对，原有资料保持不变。'
          return
        }
        status.textContent = data.clip ? '同一片段的修订' : '全部片段'
        get('historyRange').textContent = (data.offset+1)+'–'+(data.offset+data.rows.length)+' / 共 '+data.total+' 条'
        get('historyUnits').hidden = false
        all.hidden = !data.clip
        older.hidden = newer.hidden = data.total <= pageSize
        older.disabled = data.offset+data.rows.length >= data.total
        if (!older.disabled && data.offset+pageSize > 2147483647) {
          older.disabled = true
          get('historyRange').textContent += ' · 已到翻页上限'
        }
        newer.disabled = data.offset === 0
        rows.dataset.page = String(data.seq)
        rows.replaceChildren(...data.rows.map(entry))
        if (back) {
          reveal(rows.children[card.returnTo.index].querySelector('.historyVersions'))
          card.returnTo = null
        }
      }

      function read(op,index) {
        if (review.busy() || stage !== 'history' || pendingRead || !card || (!page && op !== 'history')) return
        const id = nextSequence()
        const task = {id,op,clip:page?.clip ?? null,offset:page?.offset ?? 0,total:page?.total}
        let binding = page?.seq ?? card.grant
        if (op === 'history') binding += ':'+index
        else if (op === 'versions') {
          card.returnTo = {page,index}
          task.clip = page.rows[index].clip
          task.total = null
          task.offset = 0
          binding += ':'+index
        } else if (op === 'all') {
          if (!page.clip) return
          task.clip = null
          task.offset = card.returnTo.page.offset
          task.total = card.returnTo.page.total
        } else {
          task.offset += op === 'older' ? pageSize : -pageSize
          if (task.offset < 0 || task.offset >= task.total) return
        }
        clear()
        status.dataset.error = 'false'
        status.textContent = '正在读取核对历史…'
        body.scrollTop = 0
        body.focus({preventScroll:true})
        if (!id) return fail('invalid')
        pendingRead = task
        timer = setTimeout(()=>{ if (pendingRead === task) fail('timeout') },16000)
        try { bridge.postMessage('library.'+op+':'+id+':'+binding) }
        catch { fail('archive') }
      }

      function open(row,index,button,grant) {
        if (!grant || card || stage !== 'idle') return
        card = {row,button,grant}
        controls('history')
        get('historyScope').textContent = previous.readOnly ?
          '此窗口只读，仅显示已保存的核对记录，不含本窗口草稿。' :
          '原有记录只读。恢复旧版会追加一条新记录，保留本窗口草稿。'+
          (review.pending() ? '请先在录像库查证上次核对。' : '')
        get('historyFile').open = false
        get('historyName').textContent = row.name
        get('historyDigest').textContent = 'SHA-256  '+row.fingerprint.slice(0,6)+'…'+row.fingerprint.slice(-6)
        box.showModal()
        read('history',index)
      }

      function reset() {
        clearTimeout(timer)
        page = pendingRead = card = null
        if (box.open) box.close()
        clear()
        get('historyName').textContent = get('historyDigest').textContent = status.textContent = ''
      }

      function close() {
        if (review.busy() || stage !== 'history' || !card) return
        const origin = card.button
        reset()
        controls('idle')
        reveal(origin)
      }

      all.addEventListener('click',()=>read('all'))
      newer.addEventListener('click',()=>read('newer'))
      older.addEventListener('click',()=>read('older'))
      get('historyBack').addEventListener('click',close)
      box.addEventListener('cancel',event=>{ event.preventDefault(); close() })
      return {open,reset,receive}
    }

    // Quality history and camera history use different clocks, grants and actions.
    // A camera view never authorizes editing, opening media, or using a calibration.
    function cameraTools(nextSequence, invalidate) {
      const box = get('cameraDialog')
      const body = box.querySelector('.panel-body')
      const status = get('cameraStatus')
      const summary = get('cameraSummary')
      const rows = get('cameraRows')
      const back = get('cameraReturn')
      const prior = get('cameraPrev')
      const more = get('cameraNext')
      const abort = get('cameraCancel')
      const events = get('cameraEvents')
      const sections = get('cameraSections')
      const details = {scans:'扫描范围',stable:'稳定证据',risks:'原始风险',opinions:'原始意见',anchors:'标定锚点'}
      const reasons = {
        cut:'切镜',motion:'机位移动',lines:'场线异常',fade:'渐变过渡',occlusion:'遮挡',uncertain:'变化待核',
        unscanned:'未扫描',unstable:'稳定性未确认',conflict:'意见冲突',dismiss:'排除切点'
      }
      const directions = {'baseline-a':'底线 A','baseline-b':'底线 B','sideline-a':'边线 A','sideline-b':'边线 B'}
      const notes = {
        busy:'档案正忙，请关闭后稍后重试。', timeout:'等待超时，请关闭并刷新录像库。若仍无响应，请重新打开羽迹。',
        stale:'档案已有更新，请关闭并刷新录像库后重新选择。', denied:'请检查档案读取权限，关闭后重试。',
        space:'磁盘空间不足，请腾出空间后重试。', conflict:'记录存在冲突，请关闭并刷新录像库后核对。',
        archive:'当前无法核验历史，请关闭并刷新录像库。', missing:'所需记录不可用，请关闭并刷新录像库。',
        invalid:'无法核验本次回复，请关闭并刷新录像库后重试。'
      }
      const limit = 4
      let card = null
      let page = null
      let task = null
      let timer

      const number = (n,max=999999999999)=>nonnegative(n) && n<=max
      const flag = n=>typeof n === 'boolean'
      const integer = n=>typeof n === 'string' && n.length<=20 && /^(?:0|-?[1-9]\d*)$/.test(n)
      const pts = n=>integer(n) && BigInt(n)>=-9223372036854775807n && BigInt(n)<=9223372036854775807n
      const exact = (a,b)=>a===b || (a!==null && typeof a==='object' && b!==null && typeof b==='object'
        && Array.isArray(a)===Array.isArray(b) && Object.keys(a).length===Object.keys(b).length
        && Object.keys(a).every(k=>Object.hasOwn(b,k) && exact(a[k],b[k])))
      function validSummary(s) {
        if (!matches(s,['head','frames','stream','rotation','first','end','numerator','denominator',
          'events','sections','pending','links']) || !number(s.head,previous.rev) ||
          !number(s.frames,20000000) || !s.frames || !number(s.stream,31) ||
          ![0,90,180,270].includes(s.rotation) || !pts(s.first) || !integer(s.end) ||
          BigInt(s.end)>18446744073709551614n || BigInt(s.end)-BigInt(s.first)<BigInt(s.frames) ||
          BigInt(s.first)+BigInt(s.frames-1)>9223372036854775807n ||
          !number(s.events,s.head-1) || !s.events || !number(s.sections,s.frames) || !s.sections ||
          !number(s.pending,s.events) || !number(s.links,s.events-s.pending) ||
          !number(s.numerator,2147483647) || !s.numerator ||
          !number(s.denominator,2147483647) || !s.denominator) return false
        let a=s.numerator,b=s.denominator
        while (b) [a,b]=[b,a%b]
        return a===1 && (!card.summary || exact(s,card.summary))
      }

      function validRows(data) {
        const {view,offset,total,rows:list,summary:s}=data
        const frame = p=>pts(p) && BigInt(s.first)<=BigInt(p) && BigInt(p)<BigInt(s.end) &&
          (s.frames!==1 || p===s.first)
        const interval = v=>matches(v,['first','stop']) && frame(v.first) &&
          (v.stop===null || (frame(v.stop) && BigInt(v.first)<BigInt(v.stop)))
        const opinion = r=>interval(r.span) && (r.cut===null ? r.reason==='dismiss' :
          frame(r.cut) && r.cut!==s.first && ['cut','motion','lines'].includes(r.reason) &&
          BigInt(r.span.first)<=BigInt(r.cut) && BigInt(r.cut)<BigInt(r.span.stop ?? s.end))
        const ordered = (a,allowed)=>Array.isArray(a) && a.length<=allowed.length &&
          a.every((v,i)=>allowed.includes(v) && (!i || v>a[i-1]))
        const seam = (a,b)=>view==='events' ? a.revision>b.revision :
          view==='sections' ? a.stop===b.start && a.span.stop===b.span.first : a.position+1===b.position
        const parent = card.parent
        const origin = parent?.page.rows[parent.index]
        const seen = new Set()
        for (let i=0;i<list.length;i++) {
          const r=list[i], n=offset+i
          if (!r || typeof r!=='object') return false
          if (view==='events') {
            const shape = keys=>matches(r,['kind','revision',...keys])
            const target = id=>number(id,r.revision-1) && id>=2
            if (!number(r.revision,s.head-n) || r.revision<total-n+1 || (!n && r.revision!==s.head)) return false
            switch (r.kind) {
              case 'scan':
                if (!shape(['level','pending','counts']) || !['NORMAL','FINE'].includes(r.level) ||
                    !flag(r.pending) || !matches(r.counts,['scans','stable','risks','opinions']) ||
                    !Object.values(r.counts).every(v=>number(v,1048576)) || !r.counts.scans || r.counts.stable) return false
                break
              case 'adopt': if (!shape(['scan']) || !target(r.scan)) return false; break
              case 'adjust':
                if (!shape(['scan','index','undone','span']) || !target(r.scan) || !number(r.index,1048575) ||
                    !flag(r.undone) || (r.span!==null && !interval(r.span))) return false
                break
              case 'edit':
                if (!shape(['span','cut','level','reason','undone']) || r.level!=='MANUAL' ||
                    !flag(r.undone) || !opinion(r)) return false
                break
              case 'undo': if (!shape(['edit']) || !target(r.edit)) return false; break
              case 'confirm': if (!shape(['span']) || !interval(r.span)) return false; break
              case 'survey':
                if (!shape(['span','anchors','direction','retained']) || !interval(r.span) || !flag(r.retained) ||
                    !number(r.anchors,Math.min(1048576,s.frames)) || !r.anchors ||
                    typeof r.direction!=='string' || !Object.hasOwn(directions,r.direction)) return false
                break
              case 'remove': if (!shape(['survey']) || !target(r.survey)) return false; break
              case 'link':
                if (!shape(['first','review','survey']) || !frame(r.first) || !target(r.review) ||
                    (r.survey!==null && (!target(r.survey) || r.review===r.survey))) return false
                break
              default: return false
            }
          } else if (view==='sections') {
            if (!matches(r,['start','stop','span','ticks','blocked','cuts']) || !interval(r.span) ||
                !number(r.start,s.frames-1) || !number(r.stop,s.frames) || r.start>=r.stop ||
                (r.start===0)!==(!n) || (r.span.first===s.first)!==(!n) ||
                (r.span.stop===null)!==(n+1===total) || (r.stop===s.frames)!==(n+1===total) ||
                !integer(r.ticks) || BigInt(r.ticks)!==BigInt(r.span.stop ?? s.end)-BigInt(r.span.first) ||
                BigInt(r.ticks)<BigInt(r.stop-r.start) || !ordered(r.cuts,['cut','lines','motion']) ||
                (!n && r.cuts.length) ||
                !ordered(r.blocked,['conflict','fade','lines','motion','occlusion','uncertain','unscanned','unstable'])) return false
          } else {
            if (!origin || r.position!==n) return false
            if (view==='anchors') {
              if (!matches(r,['position','pts']) || !frame(r.pts) || seen.has(r.pts) ||
                  BigInt(r.pts)<BigInt(origin.span.first) || BigInt(r.pts)>=BigInt(origin.span.stop ?? s.end)) return false
              seen.add(r.pts)
            } else if (view==='opinions') {
              if (!matches(r,['position','span','level','cut','reason']) || !opinion(r) || r.level!==origin.level) return false
            } else if (view==='risks') {
              if (!matches(r,['position','span','reason']) || !interval(r.span) ||
                  !['motion','fade','occlusion','lines','uncertain'].includes(r.reason)) return false
            } else if (!matches(r,['position','span']) || !interval(r.span)) return false
          }
          if (i && !seam(list[i-1],r)) return false
        }
        if (task.op==='back' && !exact(list,parent.page.rows)) return false
        if (task.op==='prev' && !seam(list.at(-1),page.rows[0])) return false
        if (task.op==='next' && !seam(page.rows.at(-1),list[0])) return false
        if (view==='anchors' && page.view==='anchors' && page.rows.some(r=>seen.has(r.pts))) return false
        return true
      }

      function validPage(data) {
        if (!matches(data,['type','seq','state','rev','token','view','event','offset','limit',
            'availability','summary','total','rows']) || data.state!=='history' || data.rev!==previous.rev ||
            data.token!==card.token || data.view!==task.view || data.event!==task.event || data.limit!==limit ||
            data.offset!==task.offset || !number(data.total) || !Array.isArray(data.rows)) return false
        if (data.availability!=='available') return task.op==='open' && ['empty','unsupported'].includes(data.availability) &&
          data.summary===null && data.total===0 && data.rows.length===0
        if (!validSummary(data.summary) || (data.offset && data.offset>=data.total) ||
            data.rows.length!==Math.min(limit,data.total-data.offset)) return false
        const total = task.event===null ? data.summary[task.view] : task.total
        return data.total===total && validRows(data)
      }

      // Subtract before converting, and never round the exact PTS or the exclusive end.
      function time(p) {
        const s=card.summary
        const ticks=BigInt(p ?? s.end)-BigInt(s.first)
        const ms=ticks*BigInt(s.numerator)*1000n/BigInt(s.denominator)
        const pad=(n,width=2)=>String(n).padStart(width,'0')
        const value=pad(ms/3600000n)+':'+pad(ms/60000n%60n)+':'+pad(ms/1000n%60n)+'.'+pad(ms%1000n,3)
        return value+(p===null ? '（片尾，排他末端 '+s.end+'）' : '（PTS '+p+'）')
      }
      const intervalText = v=>time(v.first)+' 至 '+time(v.stop)
      function entry(r,index) {
        const item=document.createElement('li')
        const title=document.createElement('h3')
        const detail=document.createElement('p')
        detail.className='camera-detail'
        item.append(title,detail)
        function note(text) {
          const node=document.createElement('p')
          node.textContent=text
          item.append(node)
        }
        function children(counts) {
          const group=document.createElement('div')
          group.className='camera-children'
          const bound=page
          for (const view of Object.keys(details)) {
            if (!Object.hasOwn(counts,view)) continue
            const link=document.createElement('button')
            link.type='button'
            link.className='secondary'
            link.dataset.detail=view
            link.textContent=details[view]+' · '+counts[view]
            link.setAttribute('aria-label',link.textContent+'，修订 '+r.revision)
            link.addEventListener('click',()=>{
              if (page===bound && rows.contains(link)) read(view,index)
            })
            group.append(link)
          }
          item.append(group)
        }
        const decision=()=>reasons[r.reason]+(r.cut===null ? '，无切点' : '，切点 '+time(r.cut))
        const undo=()=>r.undone ? '已撤销' : '未撤销'
        if (page.view==='events') {
          item.dataset.revision=String(r.revision)
          const heading='修订 '+r.revision+' · '
          switch (r.kind) {
            case 'scan':
              title.textContent=heading+(r.level==='NORMAL' ? '普通扫描' : '精扫')
              detail.textContent=r.pending ? '待采用，尚未计入当前分段。' : '已采用。下列明细保留扫描时的原始顺序。'
              children(r.counts)
              break
            case 'adopt':
              title.textContent=heading+'采用扫描'
              detail.textContent='采用扫描修订 '+r.scan+'。'
              break
            case 'adjust':
              title.textContent=heading+'风险调界 · '+undo()
              detail.textContent='扫描修订 '+r.scan+' 的第 '+(r.index+1)+' 条原始风险'
              note(r.span ? '调整为 '+intervalText(r.span) : '排除该风险，原始风险仍可查阅。')
              break
            case 'edit':
              title.textContent=heading+'人工判定 · '+undo()
              detail.textContent=decision()
              note('判定范围 '+intervalText(r.span))
              break
            case 'undo':
              title.textContent=heading+'撤销'
              detail.textContent='撤销人工修订 '+r.edit+'。'
              break
            case 'confirm':
              title.textContent=heading+'稳定确认'
              detail.textContent=intervalText(r.span)
              break
            case 'survey':
              title.textContent=heading+'场地标定 · '+directions[r.direction]
              detail.textContent=r.retained ? '标定已保留，使用前仍需核实。' : '标定未保留，不能据此沿用。'
              note('当时适用范围 '+intervalText(r.span))
              children({anchors:r.anchors})
              break
            case 'remove':
              title.textContent=heading+'移除标定'
              detail.textContent='移除标定修订 '+r.survey+'。'
              break
            case 'link':
              title.textContent=heading+'核对关联'
              detail.textContent='机位修订 '+r.revision+' 后补关联拍摄核对 '+r.review+
                (r.survey===null ? '，未关联标定' : ' 与标定 '+r.survey)+'，原核对内容未改。'
              note('核对起点 '+time(r.first))
              break
          }
        } else if (page.view==='sections') {
          title.textContent='区间 '+(page.offset+index+1)+' · 帧序号 ['+r.start+', '+r.stop+') · '+r.ticks+' 刻度'
          detail.textContent=intervalText(r.span)
          const labels = terms=>terms.map(code=>reasons[code]).join('、')
          note('段首切点 · '+(labels(r.cuts) || '无'))
          note('整段限制 · '+(labels(r.blocked) || '未见阻断项，仍需另核标定。'))
        } else {
          title.textContent=details[page.view]+' · 第 '+(r.position+1)+' 条'
          if (page.view==='anchors') detail.textContent=time(r.pts)
          else {
            if (page.view==='risks') title.textContent+=' · '+reasons[r.reason]
            if (page.view==='opinions') title.textContent+=' · '+(r.level==='NORMAL' ? '普通扫描' : '精扫')+' · '+decision()
            detail.textContent=intervalText(r.span)
          }
        }
        return item
      }

      function clear() {
        rows.replaceChildren()
        summary.replaceChildren()
        get('cameraRange').textContent=''
        summary.hidden=get('cameraViews').hidden=back.hidden=prior.hidden=more.hidden=abort.hidden=true
        events.disabled=sections.disabled=prior.disabled=more.disabled=true
        status.dataset.error='false'
      }
      function focusBody() {
        body.scrollTop=0
        body.focus({preventScroll:true})
      }
      function show(data,op) {
        page=data
        abort.hidden=true
        if (!data.summary) {
          status.textContent=data.availability==='empty' ? '本片暂无已保存的机位历史。' :
            '此档案不支持机位历史，已有资料保持不变。'
          focusBody()
          return
        }
        const s=card.summary=data.summary
        summary.hidden=false
        summary.textContent='档案版本 '+data.rev+' · 本片最新修订 '+s.head+' · 待采用扫描 '+s.pending+' 次 · 核对关联 '+s.links+' 条'
        const units=document.createElement('p')
        units.textContent='主流序号 '+s.stream+' · 时基 '+s.numerator+'/'+s.denominator+' 秒 · 首帧 PTS '+s.first+
          ' · 共 '+s.frames+' 帧 · 旋转 '+s.rotation+'°。时间从首帧算起，显示至毫秒。帧序号从 0 开始，区间含起点，不含终点。'
        summary.append(units)
        const child=data.event!==null
        const history=data.view==='events'
        back.hidden=!child
        get('cameraViews').hidden=child
        events.disabled=child || history
        sections.disabled=child || !history
        events.setAttribute('aria-pressed',String(history))
        sections.setAttribute('aria-pressed',String(data.view==='sections'))
        const label=child ? '修订 '+data.event+' · '+details[data.view] :
          history ? '修订记录 · 从新到旧' : '时间区间 · 从片首起'
        status.textContent=label+(data.total ? '' : ' · 本次无记录')
        get('cameraRange').textContent=(data.total ? (data.offset+1)+'–'+(data.offset+data.rows.length)+' / ' : '')+
          '共 '+data.total+' 条'
        prior.textContent=history ? '较新一页' : '上一页'
        more.textContent=history ? '较早一页' : '下一页'
        prior.hidden=more.hidden=data.total<=limit
        prior.disabled=!data.offset
        more.disabled=data.offset+data.rows.length>=data.total
        rows.setAttribute('aria-label',label)
        rows.replaceChildren(...data.rows.map(entry))
        if (op==='back') {
          const {index,detail,scroll}=card.parent
          card.parent=null
          body.scrollTop=scroll
          reveal(rows.children[index].querySelector('[data-detail="'+detail+'"]'))
        } else focusBody()
      }

      function release(id) {
        if (card.released) return true
        card.released=true
        try { bridge.postMessage('camera.close:'+id+':'+card.token); return true }
        catch { return false }
      }
      function reset() {
        clearTimeout(timer)
        if (card && (task || page)) release(task?.seq ?? page.seq)
        if (box.open) box.close()
        card=task=page=null
        clear()
        get('cameraName').textContent=get('cameraDigest').textContent=get('cameraMode').textContent=status.textContent=''
      }
      function leave() {
        const {origin,lost}=card
        reset()
        invalidate()
        const note=get('searchNote')
        if (lost) {
          note.dataset.error='true'
          note.textContent='本机服务失联，请重新打开羽迹。'
          reveal(note)
          return
        }
        note.textContent=''
        controls('idle')
        reveal(records.contains(origin) ? origin : get('searchSummary'))
      }
      function fail(hint,lost=false) {
        clearTimeout(timer)
        card.lost=lost
        task=page=card.parent=null
        invalidate()
        clear()
        if (!box.open) return leave()
        status.dataset.error='true'
        status.textContent='无法读取机位历史。'+(lost ? '本机服务失联或等待超时，请重新打开羽迹。' : notes[hint])
        focusBody()
      }
      function receive(data) {
        if (stage!=='camera' || !task || data.seq!==task.seq) return
        clearTimeout(timer)
        const failed=data.state==='failed' && matches(data,['type','seq','state','hint']) &&
          typeof data.hint==='string' && Object.hasOwn(notes,data.hint)
        const cancelled=data.state==='cancelled' && matches(data,['type','seq','state'])
        if (!failed && !cancelled && !validPage(data)) return fail('invalid',!release(task.seq))
        if (task.cancelling || cancelled) {
          page=task=card.parent=null
          invalidate()
          clear()
          if (!box.open) return leave()
          status.textContent='已取消读取机位历史。关闭后可重新选择录像。'
          focusBody()
        } else if (failed) fail(data.hint)
        else {
          const op=task.op
          task=null
          show(data,op)
        }
      }
      function read(op,index) {
        if (!card || stage!=='camera' || !box.open || task || (op!=='open' && !page?.summary)) return
        const target={op,view:'events',event:null,offset:0}
        let binding=page?.seq
        if (op==='open') binding=card.grant+':'+index
        else if (op==='events' || op==='sections') {
          if (page.event!==null || page.view===op) return
          target.view=op
        } else if (op==='back') {
          if (!card.parent || page.event===null) return
          target.offset=card.parent.page.offset
        } else if (op==='next' || op==='prev') {
          target.offset=page.offset+(op==='next' ? limit : -limit)
          if (target.offset<0 || target.offset>=page.total) return
          target.view=page.view
          target.event=page.event
          target.total=page.total
        } else {
          if (page.view!=='events' || !Object.hasOwn(details,op)) return
          const r=page.rows[index]
          if (!r || (op==='anchors' ? r.kind!=='survey' : r.kind!=='scan')) return
          target.view=op
          target.event=r.revision
          target.total=op==='anchors' ? r.anchors : r.counts[op]
          binding+=':'+index
          card.parent={page,index,detail:op,scroll:body.scrollTop}
        }
        target.seq=nextSequence()
        if (!target.seq) return fail('invalid',page && !release(page.seq))
        task=target
        clear()
        abort.hidden=abort.disabled=false
        status.textContent='正在读取机位历史…'
        focusBody()
        // The host owns the poll loop and its 130 s watchdog. A silent host
        // cannot safely give its pipe back to another operation.
        timer=setTimeout(()=>{
          if (task!==target) return
          release(task.seq)
          fail('timeout',true)
        },135000)
        try { bridge.postMessage('camera.'+op+':'+task.seq+':'+card.token+':'+binding) }
        catch { fail('archive',true) }
      }
      function close(exit) {
        if (!card || !box.open || stage!=='camera') return
        if (task) {
          task.cancelling=true
          abort.disabled=true
          status.textContent='正在取消读取机位历史…'
          if (exit) {
            box.close()
            const note=get('searchNote')
            note.dataset.error='false'
            note.textContent=status.textContent
            reveal(note)
          } else focusBody()
          if (!release(task.seq)) fail('archive',true)
        } else if (exit) {
          if (page && !release(page.seq)) card.lost=true
          leave()
        }
      }
      function open(row,index,origin,grant,token) {
        if (!grant || card || stage!=='idle' || review.busy()) return
        card={origin,grant,token}
        controls('camera')
        get('cameraFile').open=false
        get('cameraName').textContent=row.name
        get('cameraDigest').textContent='SHA-256  '+row.fingerprint.slice(0,6)+'…'+row.fingerprint.slice(-6)
        get('cameraMode').className='method '+row.mode
        get('cameraMode').textContent=modeText(row.mode)
        box.showModal()
        read('open',index)
      }
      box.addEventListener('cancel',event=>{ event.preventDefault(); close(true) })
      get('cameraClose').addEventListener('click',()=>close(true))
      abort.addEventListener('click',()=>close(false))
      events.addEventListener('click',()=>read('events'))
      sections.addEventListener('click',()=>read('sections'))
      back.addEventListener('click',()=>read('back'))
      prior.addEventListener('click',()=>read('prev'))
      more.addEventListener('click',()=>read('next'))
      box.addEventListener('keydown',event=>{
        if (event.key!=='Tab') return
        const tabs=[...box.querySelectorAll('button:enabled,summary,[tabindex="0"]')].filter(el=>el.getClientRects().length)
        const edge=event.shiftKey ? 0 : tabs.length-1
        if (document.activeElement===tabs[edge]) {
          event.preventDefault()
          tabs[event.shiftKey ? tabs.length-1 : 0].focus()
        }
      })
      return {open,reset,receive}
    }

    // Mount only after a verified nonempty page. Merely opening a workspace or
    // receiving an import notification must not cause another query.
    function catalogTools() {
      const template = get('catalogTemplate')
      template.replaceWith(template.content.cloneNode(true))
      const keys = ['session','opponent','goal']
      const titles = ['场次','对手','练习目标']
      const inputs = prefix => ['Session','Opponent','Goal'].map(field=>get(prefix + field))
      const filters = inputs('find')
      const fields = inputs('edit')
      const columns = catalog.querySelector('.columns')
      const summary = get('searchSummary')
      const note = get('searchNote')
      const drafts = new Map()
      const editor = get('infoDialog')
      const editorBody = editor.querySelector('.panel-body')
      const editNote = get('infoNote')
      const check = get('infoCheck')
      const save = get('infoSave')
      const back = get('infoBack')
      const changes = get('infoCompare')
      const clear = get('clearFilters')
      const submit = get('findVideos')
      const maxSeq = 2147483647
      const blank = {session:'',opponent:'',goal:''}
      const trim = s => s.replace(/^\p{White_Space}+|\p{White_Space}+$/gu,'')
      const validText = s => typeof s === 'string' && s.length <= 160 && [...s].length <= 80 &&
        !/[\u0000-\u001f\u007f-\u009f\u061c\u200e\u200f\u2028-\u202e\u2066-\u2069\ud800-\udfff]/u.test(s)
      const validLabels = data => matches(data,keys) && keys.every(k=>validText(data[k]) && trim(data[k]) === data[k])
      const equal = (a,b) => keys.every(key=>a[key] === b[key])
      const encode = labels => keys.map(key=>
        btoa(String.fromCharCode(...new TextEncoder().encode(labels[key])))).join(':')
      let sequence = 0
      let view = null
      let grant = 0
      let cameraToken = null
      let inflight = null
      let editing = null
      const nextSequence = ()=>++sequence <= maxSeq ? sequence : 0
      const invalidate = ()=>{ grant = 0; cameraToken = null }
      const source = sourceTools(nextSequence,invalidate,()=>find(view.filters,0,null,'',true))
      const history = historyTools(nextSequence,invalidate)
      const camera = cameraTools(nextSequence,invalidate)

      function announce(target, text, error = false) {
        target.dataset.error = String(error)
        target.textContent = text
      }

      function setInputs(boxes, labels) {
        boxes.forEach((box,i)=>{ box.value = labels[keys[i]] })
      }

      function readInputs(boxes, target) {
        const invalid = boxes.findIndex(box=>!validText(box.value))
        if (invalid !== -1) {
          announce(target, titles[invalid] + '最多 80 个字符，不能含换行或控制字符。', true)
          boxes[invalid].focus()
          return null
        }
        return Object.fromEntries(keys.map((key,i)=>[key,trim(boxes[i].value)]))
      }

      function draftHint() {
        const hint = get('draftHint')
        hint.hidden = !drafts.size
        hint.textContent = drafts.size ? '本窗口暂存 ' + drafts.size + ' 条未确认的资料。' +
          (previous.readOnly ? '回到可写状态后可核对草稿。' : '请在对应录像上核对草稿。') : ''
      }

      function lock(state) {
        if (state === 'picking') invalidate()
        const blocked = state !== 'idle'
        for (const el of [...filters, submit, clear, ...records.querySelectorAll('.record-actions button')]) {
          el.disabled = blocked
        }
      }

      function action(button, row) {
        const draft = !previous.readOnly && drafts.has(row.fingerprint)
        button.dataset.draft = String(draft)
        button.textContent = draft ? '核对草稿' : '录像资料'
        button.setAttribute('aria-label',button.textContent + ' · ' + row.name)
      }

      function openAction(kind,row,index,button) {
        if (kind === 'history') history.open(row,index,button,grant)
        else if (kind === 'camera') {
          if (cameraToken) camera.open(row,index,button,grant,cameraToken)
          else {
            invalidate()
            announce(note,'无法确认本次录像选择，请刷新录像库后重试。',true)
            reveal(note)
          }
        }
        else source.open(row,index,button,grant,kind === 'inspect')
      }

      function decorate(item, row, index) {
        const button = document.createElement('button')
        button.type = 'button'
        button.className = 'infoButton secondary'
        button.setAttribute('aria-haspopup','dialog')
        action(button,row)
        button.addEventListener('click',()=>{
          if (stage !== 'idle' || !records.contains(button)) return
          if (grant) openEditor(row,index,button)
          else find(view?.filters ?? blank,offset,{row,index})
        })
        const actions = span('','record-actions')
        function addAction(kind,label) {
          const access = document.createElement('button')
          access.type = 'button'
          access.className = kind + 'Button secondary'
          access.setAttribute('aria-haspopup','dialog')
          access.textContent = label
          access.setAttribute('aria-label',label + ' · ' + row.name)
          access.setAttribute('aria-description',modeText(row.mode) + ' · ' + item.querySelector('.digest').textContent)
          access.addEventListener('click',()=>{
            if (stage !== 'idle' || !records.contains(access)) return
            if (grant) openAction(kind,row,index,access)
            else find(view?.filters ?? blank,offset,{row,index,source:kind})
          })
          actions.append(access)
        }
        actions.append(button)
        addAction('inspect','拍摄检查')
        addAction('history','核对历史')
        addAction('camera','机位历史')
        if (row.mode === 'reference') {
          const choice = span('','reference-info')
          const method = item.querySelector('.method')
          method.replaceWith(choice)
          choice.append(method,span('未核对','source-state'))
          addAction('source','核对原片')
        }
        item.append(actions)
        if (!row.labels) return
        const labels = span('','record-labels')
        keys.forEach((key,i)=>{
          if (!row.labels[key]) return
          const field = span('','record-field')
          field.append(span(titles[i],'record-key'), span(row.labels[key],'record-value'))
          labels.append(field)
        })
        if (labels.childElementCount) item.append(labels)
      }

      function legacy(resetFilters) {
        if (resetFilters) setInputs(filters,blank)
        view = null
        invalidate()
        columns.hidden = false
        get('noMatches').hidden = true
        summary.dataset.active = 'false'
        summary.textContent = '按手填资料查找，多个条件需同时满足。'
        announce(note,'')
        draftHint()
      }

      function validFound(data, wanted) {
        if (!matches(data,['type','seq','state','rev','recordings','matched','offset','rows']) ||
            data.rev !== previous.rev || data.recordings !== previous.recordings ||
            !nonnegative(data.matched) || data.matched > data.recordings ||
            (equal(wanted.filters,blank) && data.matched !== data.recordings) ||
            data.offset !== wanted.offset || !Array.isArray(data.rows) ||
            data.rows.length !== Math.min(pageSize,Math.max(0,data.matched - data.offset))) return false
        const seen = new Set()
        for (const row of data.rows) {
          if (!matches(row,['fingerprint','name','size','mode','version','labels','prior']) ||
              !validIdentity(row) || seen.has(row.fingerprint) || !nonnegative(row.version) ||
              row.version >= 1e12 || row.version > data.rev || !validLabels(row.labels) ||
              (row.version === 0 ? row.prior !== null || !equal(row.labels,blank) : !validLabels(row.prior))) return false
          seen.add(row.fingerprint)
        }
        if (wanted.open) {
          const {row,index} = wanted.open
          const current = data.rows[index]
          if (!current || ['fingerprint','mode','size','name'].some(key=>current[key] !== row[key])) return false
        }
        return true
      }

      function present(data, wanted) {
        if (data.offset && !data.rows.length) {
          find(wanted.filters,0,null,wanted.saved,wanted.linked,wanted.quality)
          return
        }
        grant = data.seq
        cameraToken = wanted.cameraToken ?? null
        view = {filters:wanted.filters, matched:data.matched}
        offset = data.offset
        records.replaceChildren(...data.rows.map(video))
        columns.hidden = !data.matched
        get('noMatches').hidden = Boolean(data.matched)
        get('pagination').hidden = data.matched <= pageSize
        get('range').textContent = data.matched ? (offset+1) + '–' + (offset+data.rows.length) + ' 段' : ''
        checked.textContent = '最近读取 ' + new Date().toLocaleTimeString('zh-CN',{hour12:false})
        summary.dataset.active = 'true'
        summary.textContent = '匹配 ' + data.matched + ' 段，共 ' + data.recordings + ' 段'
        announce(note,wanted.linked ? '已重新关联原片。' : wanted.saved ? '录像资料已保存。' : '')
        if (!wanted.open && !wanted.quality) setInputs(filters,wanted.filters)
        controls('idle')
        if (wanted.open) {
          const index = wanted.open.index
          const line = records.children[index]
          const kind = wanted.open.source
          if (kind) openAction(kind,data.rows[index],index,line.querySelector('.'+kind+'Button'))
          else openEditor(data.rows[index],index,line.querySelector('.infoButton'))
        } else if (wanted.quality) {
          reveal(get('qualityNotice'))
        } else if (wanted.linked) {
          reveal(note)
        } else if (wanted.saved && data.rows.some(row=>row.fingerprint === wanted.saved)) {
          const index = data.rows.findIndex(row=>row.fingerprint === wanted.saved)
          reveal(records.children[index].querySelector('.infoButton'))
        } else {
          reveal(summary)
        }
      }

      function failed(task, hint) {
        invalidate()
        const messages = {
          denied:'没有写入权限或此档案暂不支持修改资料。只有新建的可写档案能保存。',
          stale:'档案已有更新，请刷新后核对。', conflict:'资料冲突，请刷新后核对。',
          timeout:'等待超时，请刷新后核对结果。', space:'空间不足，请先腾出磁盘空间。',
          busy:'档案正忙，请稍后重试。', invalid:'资料或回复格式无效，请刷新后核对。'
        }
        const detail = hint === 'denied' && !task.write ? '没有读取权限，请刷新后重试。'
          : messages[hint] || '本机档案暂不可用，请刷新后重试。'
        if (task.write) {
          controls('editing')
          editing.retry = true
          showFields('未确认保存。' + detail + ' 返回列表会在本窗口保留草稿。',true)
          reveal(editNote)
        } else {
          controls('idle')
          const prior = task.linked ? '已重新关联原片，列表尚未更新。' :
            task.saved ? '已保存，但列表尚未更新。' : '未更新列表。'
          announce(note,prior + detail,true)
          reveal(note)
        }
      }

      function transmit(command, task) {
        clearTimeout(listTimer)
        inflight = task
        const stop = hint => {
          if (inflight !== task) return
          clearTimeout(listTimer)
          inflight = null
          failed(task,hint)
        }
        if (sequence > maxSeq) { stop('invalid'); return }
        listTimer = setTimeout(()=>stop('timeout'),16000)
        try { bridge.postMessage(command) }
        catch { stop('archive') }
      }

      function find(labels, page, open = null, saved = '', linked = false, quality = false) {
        invalidate()
        controls('finding')
        if (open?.source !== 'inspect') panel.hidden = true
        announce(note,linked ? '已重新关联原片，正在更新列表…' : saved ? '已保存，正在更新列表…' : '正在查找…')
        transmit('library.find:' + (++sequence) + ':' + page + ':' + encode(labels),
          {filters:labels,offset:page,open,saved,linked,quality})
      }

      function receive(data) {
        if (!inflight || data.seq !== sequence) return
        if (data.type === 'cameraGrant') {
          if (!inflight.write) inflight.cameraToken = !Object.hasOwn(inflight,'cameraToken') &&
            matches(data,['type','seq','token']) && typeof data.token === 'string' &&
            /^[0-9a-f]{32}$/.test(data.token) ? data.token : null
          return
        }
        const task = inflight
        inflight = null
        clearTimeout(listTimer)
        if (data.state === 'failed' && matches(data,['type','seq','state','hint']) &&
            typeof data.hint === 'string' && Object.hasOwn(hints,data.hint)) {
          failed(task,data.hint)
        } else if (!task.write && data.state === 'found' && validFound(data,task)) {
          present(data,task)
        } else if (task.write && data.state === 'saved' &&
            matches(data,['type','seq','state','rev','recordings','fingerprint','version']) &&
            data.fingerprint === editing.row.fingerprint && data.recordings === previous.recordings &&
            nonnegative(data.rev) && data.rev === previous.rev + 1 && data.version === data.rev && data.version < 1e12) {
          previous = {...previous,rev:data.rev}
          drafts.delete(data.fingerprint)
          draftHint()
          editor.close()
          editing = null
          find(view.filters,offset,null,data.fingerprint)
        } else failed(task,'invalid')
      }

      function showFields(message = '', error = false) {
        changes.hidden = save.hidden = true
        get('infoFields').hidden = false
        get('infoOptions').hidden = check.hidden = previous.readOnly || editing.retry
        fields.forEach(box=>{ box.readOnly = previous.readOnly || editing.retry })
        get('infoRestore').disabled = !editing.row.prior
        back.disabled = false
        back.textContent = editing.retry ? '返回并保留草稿' : previous.readOnly ? '关闭' :
          drafts.has(editing.row.fingerprint) ? '放弃草稿' : '取消'
        editing.proposed = null
        announce(editNote,message,error)
      }

      function openEditor(row,index,button) {
        const draft = !previous.readOnly ? drafts.get(row.fingerprint) : undefined
        controls('editing')
        editing = {row,index,button,retry:false}
        get('infoFile').open = false
        get('infoName').textContent = row.name
        get('infoDigest').textContent = 'SHA-256  ' + row.fingerprint.slice(0,6) + '…' + row.fingerprint.slice(-6)
        get('infoRevision').textContent = previous.readOnly ? '只读' : row.version ? '修订 ' + row.version : '尚未填写'
        setInputs(fields,draft ?? row.labels)
        showFields(draft ? '已带回本窗口的草稿，请与当前资料核对。' : '')
        if (draft) compare(draft)
        editor.showModal()
        editorBody.scrollTop = 0
      }

      function closeEditor() {
        if (stage !== 'editing') return
        if (editing.proposed) {
          showFields()
          fields[0].focus()
          return
        }
        const {button,row} = editing
        if (editing.retry) {
          const draft = readInputs(fields,editNote)
          if (!draft) return
          drafts.set(row.fingerprint,draft)
        } else if (!previous.readOnly) {
          drafts.delete(row.fingerprint)
        }
        draftHint()
        action(button,row)
        editor.close()
        editing = null
        controls('idle')
        reveal(button)
      }

      function line(label, value, proposed) {
        const result = span('',proposed ? 'comparison new' : 'comparison')
        result.append(span(label,'record-key'),span(value || '未填写',value ? 'record-value' : 'unset'))
        return result
      }

      function compare(labels) {
        const current = editing.row.labels
        if (equal(current,labels)) {
          announce(editNote,'内容与已存资料相同，无需保存。')
          return
        }
        changes.replaceChildren()
        keys.forEach((key,i)=>{
          if (labels[key] === current[key]) return
          const change = document.createElement('div')
          const heading = document.createElement('strong')
          heading.textContent = titles[i]
          change.className = 'change'
          change.append(heading,line('已存',current[key],false),line('改为',labels[key],true))
          changes.append(change)
        })
        check.hidden = get('infoFields').hidden = get('infoOptions').hidden = true
        changes.hidden = save.hidden = save.disabled = false
        back.textContent = '返回编辑'
        editing.proposed = labels
        announce(editNote,'仅更新这段录像的资料。旧版本仍会保留。')
        get('infoFile').open = false
        editorBody.scrollTop = 0
        editorBody.focus()
      }

      function review() {
        if (stage !== 'editing' || previous.readOnly || editing.retry || editing.proposed) return
        const value = readInputs(fields,editNote)
        if (value) compare(value)
      }

      function capture() {
        if (stage !== 'idle') return
        const value = readInputs(filters,note)
        if (value) find(value,0)
      }

      for (const box of [...filters,...fields]) {
        const query = filters.includes(box)
        box.addEventListener('keydown',event=>{
          if (event.key !== 'Enter' || event.isComposing || event.repeat) return
          event.preventDefault()
          if (query) capture()
          else review()
        })
        box.addEventListener('paste',event=>{
          if (!event.clipboardData || validText(event.clipboardData.getData('text/plain'))) return
          event.preventDefault()
          announce(query ? note : editNote,'请粘贴 80 个字符以内的单行文字，不含控制字符。',true)
        })
      }
      submit.addEventListener('click',capture)
      clear.addEventListener('click',()=>{
        if (stage === 'idle') find(blank,0)
      })
      editor.addEventListener('cancel',event=>{ event.preventDefault(); closeEditor() })
      back.addEventListener('click',closeEditor)
      check.addEventListener('click',review)
      get('infoClear').addEventListener('click',()=>{
        setInputs(fields,blank)
        announce(editNote,'已清空输入，确认保存后才会更新。')
        fields[0].focus()
      })
      get('infoRestore').addEventListener('click',()=>{
        if (!editing?.row.prior) return
        setInputs(fields,editing.row.prior)
        announce(editNote,'已填入上一版，确认保存后才会更新。')
        fields[0].focus()
      })
      save.addEventListener('click',()=>{
        if (stage !== 'editing' || previous.readOnly || !grant || !editing.proposed) return
        controls('saving')
        save.disabled = back.disabled = true
        announce(editNote,'正在保存…')
        const {index,row,proposed} = editing
        transmit('library.annotate:' + (++sequence) + ':' + grant + ':' + index + ':' +
          row.version + ':' + encode(proposed), {write:true})
      })
      return {
        legacy, decorate, lock, receive, source:source.receive, history:history.receive,
        camera:camera.receive,
        takeDraft:source.takeDraft,
        refreshQuality() {
          source.reset(true)
          history.reset()
          find(view?.filters ?? blank,offset,null,'',false,true)
        },
        matchesCount: ()=>view?.matched,
        turnTo: page=>find(view.filters,page),
        reset() {
          source.reset()
          history.reset()
          camera.reset()
          inflight = editing = view = null
          invalidate()
          if (editor.open) editor.close()
          setInputs(fields,blank)
          setInputs(filters,blank)
        }
      }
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
      const unverified = data.hint === 'unverified'
        && ['picking','starting','running','cancelling','abandon'].includes(stage)
        && data.name === '' && data.mode === '' && data.phase === ''
        && data.size === 0 && data.free === 0 && data.done === 0 && data.total === 0
      return matches(data,['type','seq','state','name','size','free','copyBytes','mode','phase','done','total','hint'])
        && (data.name === '' || validName(data.name))
        && (data.mode === '' || validMode(data.mode))
        && (data.phase === '' || typeof data.phase === 'string' && Object.hasOwn(phases,data.phase))
        && [data.size,data.free,data.done,data.total].every(nonnegative) && data.done <= data.total
        && nonnegative(data.copyBytes) && (data.state === 'selected' ? data.copyBytes <= data.size : data.copyBytes === 0)
        && (data.state === 'failed' ? typeof data.hint === 'string' && (Object.hasOwn(hints,data.hint) || unverified)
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
        search?.reset()
        review.reset()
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
        if (data.type === 'quality' || data.type === 'qualityReturn') review.receive(data)
        else if (data.type === 'catalog' || data.type === 'cameraGrant') search?.receive(data)
        else if (data.type === 'library') showList(data)
        else if (data.type === 'history') search?.history(data)
        else if (data.type === 'camera') search?.camera(data)
        else if (data.type === 'source' || data.type === 'sample') search?.source(data)
        else if (!['finding','editing','saving','source','history','lookup','camera'].includes(stage)) update(data)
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

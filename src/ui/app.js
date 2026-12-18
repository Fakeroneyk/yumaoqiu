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
    if (pending || button.hidden) return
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
      if (ready) privacy.receive(data)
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
    previous = {archive, id:data.id, rev:data.rev}
    count.textContent = recordings + ' 段'
    checked.textContent = '最近读取 ' + new Date().toLocaleTimeString('zh-CN',{hour12:false})
    mode.dataset.access = readOnly ? 'read' : 'write'
    display({
      title: recordings === 0 ? '还没有录像' : '已读取录像库',
      detail: (readOnly ? '此窗口只能查看档案状态。' : '本机档案已打开。') + '当前版本暂不支持导入和播放录像。',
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
  if (bridge && typeof bridge.addEventListener === 'function' && typeof bridge.postMessage === 'function') {
    document.querySelector('.privacy').hidden = false
    bridge.addEventListener('message', onStatus)
    button.addEventListener('click', request)
    request()
  } else {
    failure('请从羽迹桌面应用打开录像库。')
  }
})()

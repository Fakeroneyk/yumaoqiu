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
  }

  function request() {
    if (pending || button.hidden) return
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
    if (!pending) return
    const data = event.data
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
      }
    }
  }

  if (bridge && typeof bridge.addEventListener === 'function' && typeof bridge.postMessage === 'function') {
    document.querySelector('.privacy').hidden = false
    bridge.addEventListener('message', onStatus)
    button.addEventListener('click', request)
    request()
  } else {
    failure('请从羽迹桌面应用打开录像库。')
  }
})()

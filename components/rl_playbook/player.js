// The video lives only in this page. Nothing about the file enters the ledger.
;(() => {
  'use strict'
  const $ = id => document.getElementById(id)
  const {clock} = globalThis.RallyBook
  const main = document.querySelector('main')
  const workspace = $('workspace')
  const picker = $('videoFile')
  let current = null

  function active() {
    return !main.inert && !workspace.hidden && !document.hidden
  }

  // Only advice tied to the edited fields or the current playback position
  // expires on those changes. Keep load, failure and pending seek feedback.
  let advice = null
  function expire(kind) {
    if (advice === kind) message('')
  }
  function message(text, error = false, reveal = false, kind = null) {
    advice = kind
    const area = $('videoStatus')
    area.classList.toggle('problem', error)
    area.textContent = text
    if (reveal && active()) {
      area.focus({preventScroll:true})
      area.scrollIntoView({block:'nearest'})
    }
  }

  function controls() {
    const ready = !!current?.ready
    const confirmed = ready && current.confirmed
    $('player').classList.toggle('attached', !!current)
    $('pickVideo').hidden = !!current
    $('videoIntro').hidden = !!current
    $('closeVideo').hidden = !current
    $('videoStage').hidden = !current
    $('videoInfo').hidden = !ready
    $('useVideo').hidden = !ready || confirmed
    $('videoTools').hidden = !confirmed
    $('videoHint').hidden = !ready
  }

  function release() {
    const entry = current
    current = null
    if (entry) {
      entry.listeners.abort()
      clearTimeout(entry.loading)
      clearTimeout(entry.jump?.timer)
      const video = entry.video
      video.pause()
      video.removeAttribute('src')
      video.load()
      video.remove()
      URL.revokeObjectURL(entry.url)
    }
    picker.value = ''
    for (const name of ['videoName','videoDuration','position']) $(name).textContent = ''
    controls()
  }

  function failed(text) {
    const restore = $('player').contains(document.activeElement)
    release()
    message(text + ' 可换一段本机 MP4 或 WebM，也可继续手录。', true)
    if (restore && active()) $('pickVideo').focus()
  }

  function durationOK(video) {
    return Number.isFinite(video.duration) && video.duration >= 0.001 && video.duration < 360000
  }

  function readable(video) {
    return durationOK(video) && video.videoWidth > 0 && video.videoHeight > 0 &&
      !video.error && !video.seeking && video.readyState >= 2 &&
      Number.isFinite(video.currentTime) && video.currentTime >= 0 && video.currentTime <= video.duration
  }

  function showPosition(video) {
    if (readable(video)) $('position').textContent = clock(Math.floor(video.currentTime * 1000))
  }

  function accept(file) {
    const type = file.type.toLowerCase()
    if (!file.size || !/\.(mp4|webm)$/i.test(file.name) ||
        (type && !['video/mp4','video/webm'].includes(type))) {
      failed('请选择非空的本机视频文件。')
      return
    }

    const video = document.createElement('video')
    video.id = 'film'
    video.preload = 'auto'
    video.muted = true
    video.playsInline = true
    video.disableRemotePlayback = true
    video.disablePictureInPicture = true
    video.setAttribute('controlslist', 'noremoteplayback nodownload')
    video.setAttribute('aria-label', '录像画面，初始静音')
    const entry = {video, ready:false, confirmed:false, listeners:new AbortController(),
      url:URL.createObjectURL(file), jump:null}
    current = entry
    function on(name, action) {
      video.addEventListener(name, () => {
        if (current === entry) action()
      }, {signal:entry.listeners.signal})
    }

    on('error', () => failed('浏览器无法播放此录像。请检查文件或编码格式。'))
    on('loadedmetadata', () => {
      if (!durationOK(video) || !video.videoWidth || !video.videoHeight)
        failed('没有可用的视频画面，或时长不在支持范围内。')
    })
    on('durationchange', () => {
      if (entry.ready && (!durationOK(video) || video.duration !== entry.duration))
        failed('播放时长已变化，请重新核对录像。')
    })
    on('loadeddata', () => {
      if (entry.ready) return
      if (!readable(video)) {
        failed('无法读取开头的画面。')
        return
      }
      clearTimeout(entry.loading)
      entry.ready = true
      entry.duration = video.duration
      video.controls = true
      $('videoName').textContent = file.name
      $('videoDuration').textContent = '时长 ' + clock(Math.floor(video.duration * 1000))
      showPosition(video)
      controls()
      message('请核对画面、场次和剪辑版本。确认后可取时间、按已记回合回看。')
    })
    on('seeking', () => expire('position'))
    on('play', () => {
      expire('position')
      if (!active() || entry.jump || !entry.ready) video.pause()
    })
    on('timeupdate', () => showPosition(video))
    on('seeked', () => {
      showPosition(video)
      if (!entry.jump || video.seeking) return
      video.pause()
      const jump = entry.jump
      clearTimeout(jump.timer)
      entry.jump = null
      if (!readable(video) || Math.abs(video.currentTime - jump.start / 1000) > 0.05) {
        message('未能定位到所记时间，请手动检查进度条。', true)
        return
      }
      message('已暂停在回合 #' + jump.id + ' 的开始附近。手录区间 ' +
        clock(jump.start) + ' – ' + clock(jump.end) + '，请核对画面。', false, false, 'position')
    })

    controls()
    $('videoStage').replaceChildren(video)
    $('closeVideo').focus({preventScroll:true})
    message('正在读取本机画面，可随时关闭录像。')
    entry.loading = setTimeout(() => {
      if (current === entry && !entry.ready) failed('等候画面超时。')
    }, 15000)
    video.src = entry.url
  }

  $('pickVideo').onclick = () => {
    if (!current && active()) picker.click()
  }
  picker.onchange = () => {
    const file = picker.files[0]
    picker.value = ''
    if (!file || current || !active()) return
    try {
      accept(file)
    } catch {
      failed('无法打开此文件。')
    }
  }
  $('closeVideo').onclick = () => {
    if (!active() || !current) return
    release()
    message('已关闭录像，已记和未提交的内容均保留。')
    $('pickVideo').focus()
  }
  $('useVideo').onclick = () => {
    if (!active() || !current?.ready || current.confirmed) return
    const video = current.video
    video.pause()
    if (!readable(video)) {
      message('画面还未就绪，请稍后确认。', true)
      return
    }
    current.confirmed = true
    showPosition(video)
    controls()
    message('播放到回合起止处，点“记为开始”和“记为结束”会暂停并填入时间。选本球结果后才记入。')
    video.focus()
  }

  function readTime(value) {
    const m = /^(?:(\d{1,2}):)?(\d{1,2}):([0-5]\d)(?:\.(\d{1,3}))?$/.exec(value)
    if (!m || Number(m[2]) >= 60) return NaN
    return ((Number(m[1] || 0) * 60 + Number(m[2])) * 60 + Number(m[3])) * 1000 +
      Number((m[4] || '').padEnd(3,'0'))
  }

  for (const id of ['from','to']) {
    $(id).addEventListener('input', () => expire('fields'))
  }

  function capture(start) {
    if (!active() || !current?.confirmed) return
    const video = current.video
    video.pause()
    const field = $(start ? 'from' : 'to')
    const other = $(start ? 'to' : 'from')
    if (field.disabled) {
      message('请先选择一条可编辑的回合。已到修订上限时只能查阅。', true)
      return
    }
    if (field.value) {
      $('detail').open = true
      message('未改动原时间。若要重新取值，请先手动清空对应时间框。', true, false, 'fields')
      return
    }
    if (current.jump || !readable(video)) {
      message('画面尚未就绪，暂不能取时间。', true)
      return
    }
    const ms = Math.floor(video.currentTime * 1000)
    const limit = Math.floor(video.duration * 1000)
    const opposite = readTime(other.value)
    if ((start ? ms >= limit : ms === 0) ||
        (other.value && (!Number.isFinite(opposite) || opposite > limit ||
          (start ? ms >= opposite : ms <= opposite)))) {
      message('请核对两端时间。结束应晚于开始，两端都须在本片之内。', true, false, 'fields')
      return
    }
    $('detail').open = true
    field.value = clock(ms)
    field.dispatchEvent(new Event('input', {bubbles:true}))
    showPosition(video)
    message('已填' + (start ? '开始' : '结束') + '时间 ' + clock(ms) +
      (other.value ? '，请点选回合结果。' : '，还需填写另一端。'), false, false, 'fields')
  }
  $('takeStart').onclick = () => capture(true)
  $('takeEnd').onclick = () => capture(false)

  function jumpTo(id, start, end) {
    if (!active()) return
    const entry = current
    if (!entry?.confirmed) {
      message('回看前请先选择并确认与此工作稿一致的本机录像。', true, true)
      return
    }
    const video = entry.video
    if (entry.jump || !readable(video)) {
      message('请等待当前画面就绪后再回看。', true, true)
      return
    }
    video.pause()
    if (end > Math.floor(video.duration * 1000)) {
      message('此回合超出当前片长，请核对录像或手录时刻。', true, true)
      return
    }
    video.focus({preventScroll:true})
    video.scrollIntoView({block:'nearest'})
    const jump = {id, start, end}
    entry.jump = jump
    jump.timer = setTimeout(() => {
      if (current === entry && entry.jump === jump) {
        entry.jump = null
        message('定位超时，请手动核对进度条。', true)
      }
    }, 8000)
    message('正在回看回合 #' + id + '…')
    try {
      video.currentTime = start / 1000
    } catch {
      clearTimeout(jump.timer)
      entry.jump = null
      message('无法定位，请手动核对进度条。', true)
    }
  }

  function addJump(actions, id, start, end) {
    if (start === null || end === null) return
    const button = document.createElement('button')
    button.type = 'button'
    button.textContent = '回看'
    button.dataset.type = 'seek'
    button.setAttribute('aria-label', '回看回合 #' + id)
    button.onclick = event => {
      event.stopPropagation()
      jumpTo(id, start, end)
    }
    actions.prepend(button)
  }
  globalThis.RallyView = Object.freeze({addJump})

  // The ledger replaces its rows on a commit, edit or discard. Any pending
  // callback and draft advice then describe an earlier version of the page.
  const rowsChanged = new MutationObserver(events => {
    // On an empty sheet, discarding a draft can leave the row list untouched.
    const rebuilt = events.some(event => event.target === $('rows'))
    const cleared = $('discard').hidden && !['from','to','note'].some(id => $(id).value)
    if (!current?.confirmed) return
    if (rebuilt) {
      clearTimeout(current.jump?.timer)
      current.jump = null
      message('')
    } else if (cleared) expire('fields')
  })
  rowsChanged.observe($('rows'), {childList:true})
  rowsChanged.observe($('discard'), {attributes:true, attributeFilter:['hidden']})

  function pauseIfHidden() {
    if (!active()) current?.video.pause()
  }
  const changes = new MutationObserver(pauseIfHidden)
  changes.observe(main, {attributes:true, attributeFilter:['inert']})
  changes.observe(workspace, {attributes:true, attributeFilter:['hidden']})
  document.addEventListener('visibilitychange', pauseIfHidden)
  window.addEventListener('pagehide', () => {
    release()
    message('')
  })
  controls()
})()

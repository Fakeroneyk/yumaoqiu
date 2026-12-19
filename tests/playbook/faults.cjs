// TEST-112B v05, with the failure paths of v03. Called on a dedicated, empty game.
'use strict'
const assert = require('node:assert/strict')

// All instrumentation is local to this document. Real blob allocation, revocation
// and timers still run. Never return an object URL to the test report.
function observePlayer() {
  const create = URL.createObjectURL, revoke = URL.revokeObjectURL
  const later = window.setTimeout, clear = window.clearTimeout
  const media = HTMLMediaElement.prototype
  const src = Object.getOwnPropertyDescriptor(media, 'src')
  const made = [], freed = [], stale = [], timers = new Map()
  let hold = false
  URL.createObjectURL = function (blob) {
    const url = create.call(this, blob)
    made.push(url)
    return url
  }
  URL.revokeObjectURL = function (url) {
    freed.push(url)
    return revoke.call(this, url)
  }
  window.setTimeout = function (fn, delay, ...args) {
    const id = later(fn, delay, ...args)
    if (delay === 15000 || delay === 8000) timers.set(id, {fn, delay})
    return id
  }
  window.clearTimeout = function (id) {
    timers.delete(id)
    return clear(id)
  }
  Object.defineProperty(media, 'src', {
    ...src,
    set(url) {
      if (!hold || this.id !== 'film') return src.set.call(this, url)
      // Explicit stall. Let the application attach the node, but no native load.
      stale.push(this)
    }
  })
  return {
    hold(value) { hold = value },
    expire(delay) {
      const live = [...timers].filter(([,timer]) => timer.delay === delay)
      if (live.length !== 1) return false
      const [id, timer] = live[0]
      window.clearTimeout(id)
      timer.fn()
      return true
    },
    lateEvents() {
      for (const node of stale)
        for (const name of ['loadedmetadata','loadeddata','error','timeupdate','seeked'])
          node.dispatchEvent(new Event(name))
      return stale.length
    },
    counts() {
      return [made.length, freed.length, new Set(made).size,
        freed.every((url,i) => url === made[i]), timers.size]
    },
    restore() {
      Object.defineProperty(media, 'src', src)
      window.setTimeout = later
      window.clearTimeout = clear
      URL.createObjectURL = create
      URL.revokeObjectURL = revoke
    }
  }
}

async function faults(p, files) {
  const checks = []
  const source = files['red-blue.mp4']
  const pick = data => p.locator('#videoFile').setInputFiles(data)
  const click = id => p.locator('#'+id).click()
  const status = expected => p.locator('#videoStatus').filter({hasText:expected}).waitFor()
  const watch = await p.evaluateHandle(observePlayer)
  const counts = () => watch.evaluate(w => w.counts())
  const expire = async delay => assert.equal(await watch.evaluate((w,d) => w.expire(d),delay),true)
  const snapshot = () => p.evaluate(() => {
    const el = id => document.getElementById(id)
    return {
      score:['scoreA','scoreB'].map(id => el(id).textContent),
      revision:el('revision').textContent,
      rows:[...el('rows').children].map(row => [row.id,row.textContent]),
      fields:['from','to','note'].map(id => el(id).value),
      controls:['undo','redo','discard'].map(id => [el(id).disabled,el(id).hidden]),
      dialog:el('confirm').open
    }
  })
  let expected, made = 0
  async function detached(pattern) {
    if (pattern) await status(pattern)
    await p.locator('#pickVideo').waitFor()
    const empty = await p.evaluate(() => {
      const el = id => document.getElementById(id)
      // A queued activation after failure must not fill an empty draft field.
      el('takeStart').click()
      return !document.querySelector('video') && !el('videoFile').files.length &&
        ['videoTools','closeVideo','useVideo','videoStage','videoInfo'].every(id => el(id).hidden) &&
        ['videoName','videoDuration','position'].every(id => !el(id).textContent)
    })
    assert.equal(empty,true)
    assert.deepEqual(await counts(),[made,made,made,true,0])
    assert.deepEqual(await snapshot(),expected)
  }
  async function load(name) {
    await pick(files[name])
    made++
    await p.locator('#useVideo').waitFor()
    await click('useVideo')
    await p.locator('#videoTools').waitFor()
    assert.equal(await p.locator('#videoName').textContent(),name)
    assert.deepEqual(await counts(),[made,made-1,made,true,0])
    assert.deepEqual(await snapshot(),expected)
  }

  try {
    if (!await p.locator('#detail').evaluate(d => d.open)) await p.locator('#detail summary').click()
    await p.locator('#to').fill('0:01.500')
    await p.locator('#note').fill('原手录内容')
    expected = await snapshot()
    assert.equal(expected.revision,'修订 0 / 1024')
    assert.deepEqual(expected.rows,[])
    assert.deepEqual(expected.score,['0','0'])
    assert.deepEqual(expected.fields,['','0:01.500','原手录内容'])

    // Real files and input validation. No forged media events or timeouts here.
    for (const [kind,data,blobs] of [
      ['empty',{...source,buffer:Buffer.alloc(0)},0],
      ['extension',{...source,name:'file.txt'},0],
      ['mime',{...source,mimeType:'text/plain'},0],
      ['broken',{...source,buffer:Buffer.from('not an MP4')},1],
      ['audio-only',files['audio.mp4'],1]
    ]) {
      await pick(data)
      made += blobs
      await detached(blobs ? /无法播放|没有可用的视频画面|无法读取开头/ : /非空/)
      assert.ok(await p.locator('#videoStatus.problem').isVisible())
      checks.push('file-'+kind)
    }

    // Simulate a stall before metadata, a cancellation, and malformed durations.
    await watch.evaluate(w => w.hold(true))
    for (const kind of ['load-timeout','cancel-load','zero','infinite','unknown','100-hours']) {
      await pick(source)
      made++
      await status(/正在读取/)
      assert.deepEqual(await counts(),[made,made-1,made,true,1])
      await p.evaluate(() => {
        document.querySelector('#useVideo').click()
        document.querySelector('#takeStart').click()
      })
      assert.deepEqual(await snapshot(),expected)
      if (kind === 'cancel-load') {
        await click('closeVideo')
        await detached(/已关闭/)
      } else if (kind === 'load-timeout') {
        await expire(15000)
        await detached(/超时/)
      } else {
        await p.locator('#film').evaluate((v,k) => {
          const invalid = {zero:0,infinite:Infinity,unknown:NaN,'100-hours':360000}
          Object.defineProperties(v, {
            duration:{value:invalid[k]}, videoWidth:{value:320}, videoHeight:{value:180}
          })
          v.dispatchEvent(new Event('loadedmetadata'))
        },kind)
        await detached(/时长/)
      }
      checks.push('simulated-'+kind)
    }
    await watch.evaluate(w => w.hold(false))

    // Commit the original draft by hand with no video and verify a second draft
    // survives both seek failures and a new file selection.
    await p.locator('#from').fill('0:00.250')
    await p.locator('[data-choice=A]').click()
    await p.locator('#row1 [data-type=seek]').waitFor()
    await p.locator('#detail summary').click()
    await p.locator('#note').fill('未提交的下一球')
    expected = await snapshot()
    assert.equal(expected.revision,'修订 1 / 1024')
    assert.deepEqual(expected.score,['1','0'])
    assert.deepEqual(expected.fields,['','','未提交的下一球'])
    assert.equal(expected.rows.length,1)
    assert.match(expected.rows[0][1],/0:00:00\.250 – 0:00:01\.500.*原手录内容/s)
    checks.push('manual-after-failure')

    await load('red-blue.mp4')
    const original = await p.locator('#videoStatus').textContent()
    assert.equal(await watch.evaluate(w => w.lateEvents()),6)
    assert.equal(await p.locator('#videoStatus').textContent(),original)
    assert.deepEqual(await counts(),[made,made-1,made,true,0])
    assert.deepEqual(await snapshot(),expected)
    checks.push('simulated-stale-events')
    for (const kind of ['throw','mismatch','timeout']) {
      // Override one node for one synchronous activation. Its native clock is
      // left at zero, distinct from the recorded 250 ms target.
      await p.locator('#film').evaluate((v,k) => {
        Object.defineProperty(v,'currentTime',{
          configurable:true,
          get() { return 0 },
          set() { if (k === 'throw') throw new Error('synthetic seek failure') }
        })
        try {
          document.querySelector('#row1 [data-type=seek]').click()
          if (k === 'mismatch') v.dispatchEvent(new Event('seeked'))
          if (k === 'timeout') document.querySelector('#takeStart').click()
        } finally {
          delete v.currentTime
        }
      },kind)
      if (kind === 'timeout') await expire(8000)
      await status(({throw:/无法定位/,mismatch:/未能定位/,timeout:/定位超时/})[kind])
      assert.deepEqual(await counts(),[made,made-1,made,true,0])
      assert.deepEqual(await snapshot(),expected)
      checks.push('simulated-seek-'+kind)
    }
    await p.locator('#film').evaluate(v => v.dispatchEvent(new Event('error')))
    await detached(/无法播放/)
    checks.push('simulated-error-after-confirm')
    await load('green.webm')
    await click('closeVideo')
    await detached(/已关闭/)
    checks.push('file-reopen-close')
    await load('red-blue.mp4')
    await p.evaluate(() => window.dispatchEvent(new PageTransitionEvent('pagehide',{persisted:true})))
    await detached()
    checks.push('simulated-pagehide','blob-and-timer-cleanup')
    return checks
  } finally {
    await watch.evaluate(w => w.restore())
    await watch.dispose()
  }
}

module.exports = faults

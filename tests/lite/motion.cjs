// TEST-255. Only in-memory generated videos are decoded.
'use strict'
const assert = require('node:assert/strict')
const path = require('node:path')
const {execFileSync} = require('node:child_process')
const {chromium} = require('playwright')
const root = path.resolve(__dirname, '../..')
const script = path.join(root, 'components/rl_lite/motion.js')
const ffmpeg = path.join(root, 'out/app/ddadca0cf491/core/media/ffmpeg.exe')

function sample(kind) {
  const count = kind === 'long' ? 610 : 48
  const frames = Buffer.alloc(96 * 54 * count)
  for (let n = 0; n < count; n++) {
    const active = kind === 'long' || (n >= 8 && n < 16) || (n >= 32 && n < 40)
    for (let y = 0; y < 54; y++) {
      for (let x = 0; x < 96; x++) {
        const bg = 35 + (x > 48 ? 50 : 0)
        const bright = kind === 'exposure' && active
        const moving = (kind === 'move' || kind === 'long') && active &&
          y > 20 && y < 39 && Math.abs(x - 8 * (n % 8 + 1)) < 5
        frames[n * 96 * 54 + y * 96 + x] = moving ? 230 : bright ? 2 * bg + 20 : bg
      }
    }
  }
  return execFileSync(ffmpeg, ['-v','error','-nostdin','-f','rawvideo','-pixel_format','gray',
    '-video_size','96x54','-framerate',kind === 'long' ? '1' : '4','-i','pipe:0','-pix_fmt','yuv420p','-c:v','libx264',
    '-g','4','-bf','0','-movflags','frag_keyframe+empty_moov','-f','mp4','pipe:1'],
  {input:frames, windowsHide:true, timeout:10000}).toString('base64')
}

async function run() {
  const browser = await chromium.launch({channel:'msedge',headless:true,
    args:['--disable-background-networking','--disable-sync','--host-resolver-rules=MAP * ~NOTFOUND']})
  try {
    const page = await browser.newPage({offline:true, serviceWorkers:'block'})
    const requests = []
    await page.route('**/*', route => { requests.push(route.request().url()); return route.abort() })
    await page.addScriptTag({path:script})
    const result = await page.evaluate(async clips => {
      const test = async (kind, cancel) => {
        const blob = new Blob([Uint8Array.from(atob(clips[kind]), c => c.charCodeAt(0))], {type:'video/mp4'})
        const url = URL.createObjectURL(blob)
        const progress = []
        const control = new AbortController()
        if (cancel === 'before') control.abort()
        try {
          const rows = await RallyMotion.scan(url, {signal:control.signal, onProgress:ratio => {
            progress.push(ratio)
            if (cancel && ratio > 0) control.abort()
          }})
          return {rows, progress}
        } catch (e) {
          return {error:e.name}
        } finally {
          URL.revokeObjectURL(url)
        }
      }
      return [await test('still'), await test('exposure'), await test('move'),
        await test('move',true), await test('bad'), await RallyMotion.scan('invalid').then(() => false, () => true),
        await test('long'), await test('move','before')]
    }, {still:sample('still'), exposure:sample('exposure'), move:sample('move'), bad:'AA==', long:sample('long')})
    const [still, exposure, motion, abort, broken, invalid, long, cancelled] = result
    assert.deepEqual(still.rows, [])
    assert.deepEqual(exposure.rows, [])
    assert.equal(motion.rows.length, 2)
    for (const [i, {start,end}] of motion.rows.entries()) {
      assert(Number.isInteger(start) && Number.isInteger(end) && start >= 0 && end <= 12000)
      assert(start < 3000 + 6000 * i && end > 3000 + 6000 * i)
      if (i) assert(start >= motion.rows[i-1].end)
    }
    assert(motion.progress.every((v,i,a) => v >= 0 && v <= 1 && (!i || v >= a[i-1])))
    assert.equal(motion.progress.at(-1), 1)
    assert.equal(abort.error, 'AbortError')
    assert.equal(cancelled.error, 'AbortError')
    assert.equal(long.rows.length, 12)
    assert(long.progress.length <= 241)
    assert(long.rows.every(({start,end}, i, a) => start < end && start >= (i ? a[i-1].end : 0) && end <= 600000))
    assert(broken.error)
    assert(invalid)
    assert.deepEqual(requests, [])
    console.log('PASS still, exposure, moving, pre-abort, abort, broken, invalid, long, offline',motion.rows)
  } finally {
    await browser.close()
  }
}
run().catch(e => {console.error(e); process.exitCode = 1})

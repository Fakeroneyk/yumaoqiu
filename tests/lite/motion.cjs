// TEST-255, TEST-259 and TEST-265. Only in-memory generated videos are decoded.
'use strict'
const assert = require('node:assert/strict')
const path = require('node:path')
const {execFileSync} = require('node:child_process')
const {chromium} = require('playwright')
const root = path.resolve(__dirname, '../..')
const script = path.join(root, 'components/rl_lite/motion.js')
const ffmpeg = path.join(root, 'out/app/ddadca0cf491/core/media/ffmpeg.exe')

function sample(kind) {
  const count = kind === 'long' ? 610 : kind === 'continuous' ? 88 : kind === 'groups' ? 13 * 24 : 48
  const frames = Buffer.alloc(96 * 54 * count)
  for (let n = 0; n < count; n++) {
    // All except the 610-second fixture are 4 fps. Two seconds of movement
    // every six seconds leaves four seconds of still background between bouts.
    const active = n % 24 >= 8 && n % 24 < 16
    const motion = kind === 'long' || (kind === 'tail' && n < 24) ||
      ((kind === 'move' || kind === 'groups') && active) ||
      (kind === 'continuous' && n >= 8 && n < 80) ||
      (kind === 'pause' && n >= 8 && n < 40 && (n < 22 || n >= 26)) ||
      (kind === 'between' && n >= 8 && n < 40)
    // Invert the background layout at 6 s, for just one 500 ms sample
    // in the flash case. Only "between" has motion on both sides of the cut.
    const changed = n >= 24 && (kind === 'cut' || kind === 'between' || (kind === 'flash' && n < 26))
    for (let y = 0; y < 54; y++) {
      for (let x = 0; x < 96; x++) {
        const bg = 35 + ((x > 48) !== changed ? 50 : 0)
        const bright = kind === 'exposure' && active
        const moving = motion && y > 20 && y < 39 && Math.abs(x - 8 * (n % 8 + 1)) < 5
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
      const test = async (kind, cancel, range) => {
        const blob = new Blob([Uint8Array.from(atob(clips[kind]), c => c.charCodeAt(0))], {type:'video/mp4'})
        const url = URL.createObjectURL(blob)
        const progress = []
        const control = new AbortController()
        if (cancel === 'before') control.abort()
        try {
          const rows = await RallyMotion.scan(url, {...range, signal:control.signal, onProgress:ratio => {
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
      const invalidRanges = [{startMs:-1}, {startMs:1.2}, {startMs:'3'}, {startMs:12000},
        {startMs:9000, endMs:9000}, {startMs:7000, endMs:6500}, {endMs:null}, {endMs:1.1}]
      const results = [await test('still'), await test('exposure'), await test('move'),
        await test('move',true), await test('bad'), await RallyMotion.scan('invalid').then(() => false, () => true),
        await test('long'), await test('move','before'),
        await test('long',false,{startMs:600000}),
        await test('long',false,{startMs:602725, endMs:605550}),
        await test('long',false,{startMs:609900, endMs:800000}),
        await test('long',true,{startMs:600000}),
        await test('tail',false,{startMs:7000}),
        await Promise.all(invalidRanges.map(range => test('move', false, range)))]
      const scenes = {}
      for (const kind of ['continuous','pause','cut','flash','between','groups']) {
        scenes[kind] = await test(kind)
      }
      return [...results, scenes]
    }, {still:sample('still'), exposure:sample('exposure'), move:sample('move'), bad:'AA==',
        long:sample('long'), tail:sample('tail'), continuous:sample('continuous'), pause:sample('pause'),
        cut:sample('cut'), flash:sample('flash'), between:sample('between'), groups:sample('groups')})
    const [still, exposure, motion, abort, broken, invalid, long, cancelled,
      late, clipped, end, lateAbort, quiet, rejected, scenes] = result
    for (const [kind, scan] of Object.entries({still, exposure, motion, long, late, clipped, ...scenes})) {
      console.log(kind, JSON.stringify(scan.rows ?? scan.error))
    }
    const {continuous, pause, cut, flash, between, groups} = scenes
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
    assert.equal(continuous.rows.length, 1)
    assert(continuous.rows[0].start <= 2500 && continuous.rows[0].end >= 19500)
    assert.equal(pause.rows.length, 1)
    assert(pause.rows[0].start <= 2500 && pause.rows[0].end >= 9500)
    assert.deepEqual(cut.rows, [])
    assert.deepEqual(flash.rows, [])
    assert.equal(between.rows.length, 2)
    const [beforeCut, afterCut] = between.rows
    assert(beforeCut.start < 3000 && beforeCut.end >= 5500 && beforeCut.end <= 6500)
    assert(afterCut.start >= beforeCut.end && afterCut.start <= 6500 && afterCut.end > 9000)
    assert.equal(groups.rows.length, 12)
    const centers = Array.from({length:13}, (_, i) => 3000 + i * 6000)
    for (const [i, {start,end}] of groups.rows.entries()) {
      assert(start >= (i ? groups.rows[i-1].end : 0) && end <= 78000)
      assert.equal(centers.filter(t => start < t && t < end).length, 1)
    }
    assert.equal(long.rows.length, 1)
    assert(long.rows[0].start <= 2500 && long.rows[0].end >= 597500)
    assert(long.progress.length <= 241)
    assert(long.rows.every(({start,end}, i, a) => start < end && start >= (i ? a[i-1].end : 0) && end <= 600000))
    assert(late.rows.length > 0 && late.rows.every(({start,end}) => start >= 600000 && start < end && end <= 610000))
    assert.equal(late.progress.length,21)
    assert.deepEqual(clipped.rows,[{start:602725,end:605550}])
    assert.deepEqual(end.rows,[])
    assert.equal(end.progress.at(-1),1)
    assert.equal(lateAbort.error,'AbortError')
    assert.deepEqual(quiet.rows,[]) // Never compare the first tail sample to the first frame of the file.
    assert(rejected.every(item => item.error))
    console.log('PASS absolute tail, trim, near-end, late abort, quiet tail, invalid bounds',late.rows,clipped.rows)
    assert(broken.error)
    assert(invalid)
    assert.deepEqual(requests, [])
    console.log('PASS still, exposure, moving, pre-abort, abort, broken, invalid, long, offline',motion.rows)
  } finally {
    await browser.close()
  }
}
run().catch(e => {console.error(e); process.exitCode = 1})

// TEST-269. Exercise the production scanner and review queue offline.
'use strict'
const assert = require('node:assert/strict')
const path = require('node:path')
const {chromium} = require('playwright')
const {sample} = require('./full_fixture.cjs')
const seam = require('./seam_fixture.cjs')

async function checkQueue(page, joined) {
  const span = (start,end) => ({start,end})
  const first = {id:8, choice:'pending', note:'先补', start:10, end:20}
  const last = {id:2, choice:'pending', note:'已有', start:90, end:100}
  const rows = [first, {id:1, choice:'A', start:30, end:40}, {id:5, choice:'B', start:50, end:60},
    {id:7, choice:'replay', start:70, end:80}, last]
  const found = [span(0,10), span(10,20), span(20,30), span(30,40), span(45,52), span(55,61),
    span(62,65), span(68,82), span(91,95), span(100,110)]
  const queue = (found, rows) => page.evaluate(({found,rows}) => {
    for (const list of [found,rows]) {
      list.forEach(Object.freeze)
      Object.freeze(list)
    }
    return RallyMotion.reviewQueue(found,rows)
  }, {found,rows})
  // Equal, partial, enclosing and enclosed spans conflict. Touching is allowed.
  assert.deepEqual(await queue(found,rows), [found[0],first,found[2],found[6],last,found[9]])
  assert.deepEqual(await queue([],rows), [first,last])
  assert.deepEqual(await queue(found,[]), found)
  assert.deepEqual(await queue(found,[{...first,choice:'B'},...rows.slice(1)]),
    [found[0],found[2],found[6],last,found[9]])
  // Discard the full joined candidate even when only the earlier half was marked.
  assert.deepEqual(await queue(joined,[{id:1,choice:'A',start:595000,end:597000}]), [])
}

async function run() {
  const clips = {broken:'AA=='}
  for (const kind of ['short','many','multi']) clips[kind] = sample(kind).toString('base64')
  for (const kind of ['continuous','cut','pause','dark','dark-before','dark-cut','dark-after']) {
    clips[kind] = seam.sample(kind).toString('base64')
  }
  const browser = await chromium.launch({channel:'msedge',headless:true,
    args:['--disable-background-networking','--disable-sync','--host-resolver-rules=MAP * ~NOTFOUND']})
  try {
    const page = await browser.newPage({offline:true, serviceWorkers:'block'})
    const requests = [], errors = []
    page.on('pageerror', error => errors.push(error.message))
    await page.route('**/*', route => { requests.push(route.request().url()); return route.abort() })
    await page.addScriptTag({path:path.resolve(__dirname,'../../components/rl_lite/motion.js')})
    const result = await page.evaluate(async clips => {
      const urls = {}
      for (const [kind, data] of Object.entries(clips)) {
        const bytes = Uint8Array.from(atob(data), c => c.charCodeAt(0))
        urls[kind] = URL.createObjectURL(new Blob([bytes], {type:'video/mp4'}))
      }
      async function scan(kind, endMs, cancel, startMs) {
        const controller = new AbortController()
        if (cancel === 0) controller.abort()
        const progress = []
        try {
          const rows = await RallyMotion.scanAll(urls[kind] ?? 'invalid', {
            startMs, endMs, signal:controller.signal, onProgress:ratio => {
              progress.push(ratio)
              if (ratio >= cancel) controller.abort()
            }
          })
          return {rows,progress}
        } catch (e) {
          return {error:e.name,progress}
        }
      }
      try {
        const invalid = []
        for (const end of [undefined,null,0,-1,1.1,'18000',360000000,18001]) {
          invalid.push((await scan('short',end)).error)
        }
        for (const start of [null,-1,1.1,'11000',18000,18001]) {
          invalid.push((await scan('short',18000,undefined,start)).error)
        }
        return {
          origin1:await scan('short',18000,undefined,1),
          origin250:await scan('short',18000,undefined,250),
          origin499:await scan('short',18000,undefined,499),
          lastMs:await scan('short',18000,undefined,17999),
          inside:await scan('short',18000,undefined,2250),
          seam250:await scan('multi',248000,undefined,250),
          selected:await scan('multi',248000,undefined,110250),
          cropped:await scan('multi',248000,undefined,116250),
          edge:await scan('multi',248000,undefined,119000),
          tiny:await scan('multi',248000,undefined,119999),
          resumed:await scan('multi',248000,undefined,140600),
          croppedCut:await scan('cut',620000,undefined,598000),
          croppedPause:await scan('pause',620000,undefined,598000),
          dark:await scan('dark',620000,undefined,598500),
          darkBefore:await scan('dark-before',620000,undefined,598500),
          darkCut:await scan('dark-cut',620000,undefined,598500),
          darkAfter:await scan('dark-after',620000,undefined,598500),
          darkTiny:await scan('dark-cut',620000,undefined,599000),
          invalid, badUrl:await scan('invalid',1), broken:await scan('broken',18000),
          before:await scan('short',18000,0), during:await scan('multi',248000,0.51),
          final:await scan('short',18000,1), still:await scan('short',1000),
          short:await scan('short',18000), many:await scan('many',78000),
          quick:await RallyMotion.scan(urls.many), multi:await scan('multi',248000),
          trim:await scan('multi',240001), continuous:await scan('continuous',620000),
          cut:await scan('cut',620000), pause:await scan('pause',620000)
        }
      } finally {
        for (const url of Object.values(urls)) URL.revokeObjectURL(url)
      }
    }, clips)
    for (const [name,item] of Object.entries(result)) {
      console.log(name, JSON.stringify(item.rows ?? item.error ?? item))
    }
    assert(result.invalid.every(Boolean) && result.badUrl.error && result.broken.error)
    for (const which of ['before','during','final']) assert.equal(result[which].error,'AbortError')
    assert(result.during.progress.at(-1) >= 0.51 && result.during.progress.at(-1) < 1)
    assert.equal(result.quick.length,12)
    function check(name, endMs, centers) {
      const {rows,progress} = result[name]
      assert.equal(progress[0],0)
      assert.equal(progress.at(-1),1)
      assert(progress.every((v,i) => v >= 0 && v <= 1 && (!i || v >= progress[i-1])))
      assert.equal(rows.length,centers.length,name)
      for (const [i,{start,end}] of rows.entries()) {
        assert(Number.isSafeInteger(start) && Number.isSafeInteger(end))
        assert(start >= (i ? rows[i-1].end : 0) && end <= endMs)
        assert(start < centers[i] && centers[i] < end,name)
      }
    }
    check('still',1000,[])
    check('short',18000,[3000,9000,15000])
    check('many',78000,Array.from({length:13},(_,i) => 3000 + i * 6000))
    check('multi',248000,[3000,120000,139000,243000])
    check('selected',248000,[120000,139000,243000])
    // Moving the selected start within a still opening must not move all
    // later observations. Cropping into a rally still respects the first frame.
    for (const name of ['origin1','origin250','origin499']) {
      check(name,18000,[3000,9000,15000])
      assert.deepEqual(result[name].rows,result.short.rows)
    }
    check('lastMs',18000,[])
    check('inside',18000,[3000,9000,15000])
    assert.equal(result.inside.rows[0].start,2250)
    assert.deepEqual(result.inside.rows.slice(1),result.short.rows.slice(1))
    check('seam250',248000,[3000,120000,139000,243000])
    assert.deepEqual(result.seam250.rows,result.multi.rows)
    assert.deepEqual(result.selected.rows,result.multi.rows.slice(1))
    for (const [key,start] of [['cropped',116250],['edge',119000],['tiny',119999]]) {
      check(key,248000,[120000,139000,243000])
      assert.deepEqual(result[key].rows,[{start,end:126600},...result.multi.rows.slice(2)])
    }
    assert.deepEqual(result.resumed.rows,result.multi.rows.slice(3))
    for (const name of ['croppedCut','croppedPause']) check(name,620000,[599000,603000])
    check('dark',620000,[600000])
    for (const name of ['darkBefore','darkCut','darkAfter']) {
      check(name,620000,[599000,603000])
      assert(result[name].rows[0].end<=600000 && result[name].rows[1].start>=600000)
    }
    check('darkTiny',620000,[603000])
    assert(result.darkTiny.rows[0].start>=600000)
    console.log('PASS short opening in low contrast, cut before, on or after seam, dark control')
    console.log('PASS cropped seam, one-millisecond opening, cut, pause, stable later margin')
    console.log('PASS fixed sampling times, cropped opening, near end and shifted seam')
    check('trim',240001,[3000,120000,139000])
    assert.deepEqual(result.trim.rows,result.multi.rows.slice(0,3))
    check('continuous',620000,[600000])
    const [joined] = result.continuous.rows
    assert(joined.start <= 594500 && joined.end >= 605500)
    for (const kind of ['cut','pause']) check(kind,620000,[597000,603000])
    await checkQueue(page,result.continuous.rows)
    assert.deepEqual(requests,[])
    assert.deepEqual(errors,[])
    console.log('PASS full scan, joins, quick limit, cancellation, bounds, manual decisions, queue and offline')
  } finally {
    await browser.close()
  }
}
run().catch(e => {console.error(e); process.exitCode = 1})

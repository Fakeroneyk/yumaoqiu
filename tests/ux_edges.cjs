'use strict'
// REVIEW-011. Local prototype interactions only. Generate a new synthetic clip for each run.
const { chromium } = require('playwright')
const { execFileSync } = require('node:child_process')
const { createHash } = require('node:crypto')
const fs = require('node:fs')
const path = require('node:path')
const { pathToFileURL } = require('node:url')
const assert = require('node:assert/strict')

async function run() {
  const root = path.resolve(__dirname, '..')
  const target = path.resolve(process.argv[2] || path.join(root, 'out/v1.1/羽迹-v1.1-交互Demo.html'))
  const scratch = path.join(root, '.local', 'ux')
  fs.mkdirSync(scratch, { recursive: true })
  const folder = fs.mkdtempSync(path.join(scratch, 'edges-'))
  const clip = path.join(folder, 'sample.mp4')
  const digest = () => createHash('sha256').update(fs.readFileSync(target)).digest('hex')
  const results = { sha256: digest(), passed: [], failures: [], httpRequests: 0, errors: [] }
  execFileSync('ffmpeg', ['-v', 'error', '-nostdin', '-f', 'lavfi', '-i',
    'testsrc2=s=320x180:r=20:d=20', '-an', '-c:v', 'libx264', '-g', '10', clip])
  const browser = await chromium.launch({ channel: 'chrome', headless: true,
    args: ['--disable-background-networking', '--disable-sync', '--disable-component-update'] })
  results.browser = browser.version()
  try {
    const context = await browser.newContext({
      offline: true, serviceWorkers: 'block', viewport: { width: 1366, height: 900 }
    })
    await context.route(/^https?:/i, route => { results.httpRequests++; return route.abort() })
    const page = await context.newPage()
    page.setDefaultTimeout(10000)
    const dialogs = []
    let accept = false
    page.on('dialog', async dialog => {
      dialogs.push(dialog.message())
      await (accept ? dialog.accept() : dialog.dismiss())
    })
    page.on('pageerror', e => results.errors.push(e.message))
    const loc = q => page.locator(q)
    const click = q => loc(q).click()
    const wait = msg => page.waitForFunction(s => document.getElementById('wsStatus').innerText.includes(s),
      msg, { timeout: 60000 })
    const seek = async time => {
      await loc('#wsVideo').evaluate((v, t) => { v.pause(); v.currentTime = t }, time)
      await page.waitForFunction(t => {
        const v = document.getElementById('wsVideo')
        return !v.seeking && Math.abs(v.currentTime - t) < 0.001
      }, time)
    }
    const load = async () => {
      await loc('#videoInput').setInputFiles(clip)
      await wait('快速抽样完成')
    }
    const marks = async () => {
      const download = page.waitForEvent('download')
      await click('#wsExport')
      return JSON.parse(fs.readFileSync(await (await download).path(), 'utf8')).marks
    }
    const mark = async (t, note) => {
      await seek(t)
      await loc('#wsNote').fill(note)
      await click('#wsAdd')
    }
    const eraseFirst = () => loc('#wsMarks').getByText('删除', { exact: true }).first().click()
    const fine = async () => {
      await seek(5)
      await click('#wsMore')
      await wait('精扫完成')
    }
    const probe = async (name, action) => {
      dialogs.length = 0
      accept = false
      try {
        await action()
        results.passed.push(name)
        console.log('PASS', name)
      } catch (e) {
        results.failures.push({ name, reason: e.message })
        console.error('FAIL', name, e.message)
      }
    }
    await page.goto(pathToFileURL(target).href)
    await load()
    await probe('TEST-UX-01a 删除最后一条后的移除及换片取消', async () => {
      await mark(2, '保留待撤销的最后一条')
      const before = await marks()
      assert.equal(before.length, 1)
      await eraseFirst()
      assert.ok(await loc('#wsUndoMark').isEnabled())
      await click('#wsClose')
      assert.match(dialogs.at(-1) || '', /撤销/, '移除前须提示将清空撤销历史')
      assert.ok(await loc('#wsLoaded').isVisible())
      dialogs.length = 0
      await loc('#videoInput').setInputFiles({
        name: 'other.mp4', mimeType: 'video/mp4', buffer: fs.readFileSync(clip)
      })
      await page.waitForFunction(() => document.getElementById('wsError').innerText.includes('取消换片'))
      assert.match(dialogs.at(-1) || '', /撤销/, '换片前须提示将清空撤销历史')
      assert.equal(await loc('#wsName').innerText(), 'sample.mp4')
      await click('#wsUndoMark')
      assert.deepEqual(await marks(), before)
      await click('#wsUndoMark')
    })
    await probe('TEST-UX-01b 同窗精扫替换与先前标记均可撤销', async () => {
      if (await loc('#wsLoaded').isHidden()) await load()
      await fine()
      await mark(2, '精扫区间外的标记')
      await mark(7, '精扫区间内的标记')
      const before = await marks()
      assert.equal(before.length, 2)
      await eraseFirst()
      const remaining = await marks()
      assert.deepEqual(remaining, before.slice(1))
      await fine()
      assert.ok(await loc('#wsUndoMark').isEnabled(), '同窗精扫清除了撤销历史')
      const after = await marks()
      assert.equal(after.length, 1)
      assert.equal(after[0].review, true)
      await click('#wsUndoMark')
      assert.deepEqual(await marks(), remaining, '首次撤销须恢复精扫前的标记归属')
      await click('#wsUndoMark')
      assert.deepEqual(await marks(), before, '再次撤销须恢复上次删除的标记')
    })
    await probe('TEST-UX-06a 双屏清除范围、取消与确认', async () => {
      await click('#vNav a[href="#compare"]')
      await loc('#cp4SideA [data-k=file]').setInputFiles(clip)
      await click('#cp4SideB [data-k=copy]')
      await page.waitForFunction(() => document.querySelector('#cp4SideB video').readyState >= 2)
      await click('[data-cp4mode=line]')
      const canvas = id => loc('#cp4Side' + id + ' canvas')
      const hasInk = id => canvas(id).evaluate(c => c.getContext('2d')
        .getImageData(0, 0, c.width, c.height).data.some(v => v !== 0))
      for (const id of ['A', 'B']) {
        await canvas(id).click({ position: { x: 100, y: 100 } })
        await canvas(id).click({ position: { x: 180, y: 125 } })
        assert.ok(await hasInk(id), id + ' 侧画线未生效')
      }
      await click('#cp4Clear')
      assert.match(dialogs.at(-1) || '', /两侧|两边|双侧|A.*B|左右/, '确认文字须明确清除两侧')
      for (const id of ['A', 'B']) assert.ok(await hasInk(id), id + ' 侧取消后画线丢失')
      accept = true
      await click('#cp4Clear')
      assert.ok(await loc('#cp4Undo').isDisabled())
      for (const id of ['A', 'B']) assert.ok(!await hasInk(id), id + ' 侧仍有画线')
    })
    assert.equal(results.httpRequests, 0)
    assert.deepEqual(results.errors, [])
    assert.equal(digest(), results.sha256)
    assert.equal(results.failures.length, 0, '交互复审有未通过项')
  } finally {
    await browser.close()
    fs.writeFileSync(path.join(folder, 'report.json'), JSON.stringify(results, null, 2))
    console.log(path.relative(root, folder), results.sha256)
  }
}
run().catch(err => { console.error(err.message); process.exitCode = 1 })

'use strict'
// REVIEW-009 · BUG-012. Verify both lists against the individual sample rallies.
const assert = require('node:assert/strict')
const { createHash } = require('node:crypto')
const { readFileSync } = require('node:fs')
const { resolve } = require('node:path')
const { pathToFileURL } = require('node:url')
const { chromium } = require('playwright')

const html = resolve(__dirname, '../out/v1.1/羽迹-v1.1-交互Demo.html')
const digest = () => createHash('sha256').update(readFileSync(html)).digest('hex')

async function run() {
  const before = digest()
  const browser = await chromium.launch({
    channel: 'chrome', headless: true,
    args: ['--disable-background-networking', '--disable-component-update', '--disable-sync']
  })
  try {
    const context = await browser.newContext({ offline: true, serviceWorkers: 'block' })
    const errors = []
    await context.route(/^https?:/i, route => {
      errors.push('Unexpected network request')
      return route.abort()
    })
    const page = await context.newPage()
    page.on('pageerror', error => errors.push(error.message))
    await page.goto(pathToFileURL(html).href + '#brief')
    const results = await page.evaluate(() => {
      const one = selector => document.querySelector(selector)
      const all = selector => [...document.querySelectorAll(selector)]
      const update = (selector, value) => {
        const field = one(selector)
        field.value = value
        field.dispatchEvent(new Event('change', { bubbles: true }))
      }
      const names = all('#rbWho option').map(option => option.value)
      const games = all('#rbGame option').map(option => option.value)
      const alphabetical = new Intl.Collator('zh-CN')
      const results = []
      for (const mode of [0, 1]) {
        all('#mxRank button')[mode].click()
        all('#rbStage [data-order]')[mode].click()
        for (const who of names) for (const game of games) {
          update('#rbWho', who)
          update('#rbGame', game)
          const { d, p, g, rows } = window.lastRallyData
          const byTopic = new Map()
          for (const row of rows) {
            if (row.pending || !row.main) continue
            const item = byTopic.get(row.theme) || { topic: row.theme, total: 0, losses: 0 }
            item.total++
            if (!row.win) item.losses++
            byTopic.set(row.theme, item)
          }
          const ordered = [...byTopic.values()].sort((a, b) => {
            if (mode === 1) {
              if ((a.total < 6) !== (b.total < 6)) return a.total < 6 ? 1 : -1
              const byFraction = b.losses * a.total - a.losses * b.total
              if (byFraction) return byFraction
            }
            return b.losses - a.losses || b.total - a.total ||
              alphabetical.compare(a.topic, b.topic)
          })
          const expected = ordered.map(item => item.topic + ' ' + item.losses + ' / ' + item.total)
          const brief = all('#rbStage [data-topic]').map(button => {
            const counts = mode ? button.title.split(' · ')[0] : button.querySelector('span').textContent
            return button.querySelector('b').textContent + ' ' + counts
          })
          const report = all('#mxWeak [data-row]').map(button =>
            button.children[0].textContent + ' ' + button.children[1].textContent)
          results.push({ who, game, mode, selected: String(d) + p + g, expected, brief, report })
        }
      }
      return results
    })
    assert.equal(results.length, 36)
    const seen = new Set()
    for (const result of results) {
      const { who, game, mode, selected, expected, brief, report } = result
      const label = 'player=' + who + ' game=' + game + ' order=' + mode
      seen.add(label)
      assert.equal(selected, who + game, label)
      assert.ok(expected.length, label)
      assert.deepEqual(brief, expected, label + ' brief')
      assert.deepEqual(report, expected, label + ' report')
    }
    assert.equal(seen.size, 36)
    assert.deepEqual(errors, [])
    assert.equal(before, digest(), 'Review draft changed during the test')
    console.log('PASS BUG-012 · 36 combinations · Chrome ' + browser.version() + ' · ' + before)
  } finally {
    await browser.close()
  }
}

run().catch(error => { console.error(error); process.exitCode = 1 })

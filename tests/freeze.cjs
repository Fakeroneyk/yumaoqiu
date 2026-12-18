'use strict'
const assert = require('node:assert/strict')
const path = require('node:path')
const {pathToFileURL} = require('node:url')
const {createHash} = require('node:crypto')
const fs = require('node:fs')
const {chromium} = require('playwright')
const root = path.resolve(__dirname,'..')
const docs = process.argv.includes('--published') ? root : path.join(root,'out/freeze/v1.1')
const manifest = JSON.parse(fs.readFileSync(path.join(root,
    process.argv.includes('--published') ? 'docs/06-测试与验收/D3-冻结清单.json' : 'out/freeze/candidate.json'),'utf8'))

async function main() {
  const browser = await chromium.launch({channel:'chrome',headless:true,
    args:['--disable-background-networking','--disable-component-update','--disable-sync']})
  const errors = []
  const summary = {}
  try {
    const ctx = await browser.newContext({offline:true,serviceWorkers:'block',viewport:{width:1366,height:900}})
    await ctx.route(/^https?:/i,route=>{errors.push('http');return route.abort()})
    const page = await ctx.newPage()
    page.on('pageerror',e=>errors.push(e.message))
    page.setDefaultTimeout(5000)
    const links = new Map()
    let tips = 0
    for (const [name,hash] of Object.entries(manifest.frozen)) {
      const file = path.join(docs,name)
      const url = pathToFileURL(file).href
      assert.equal(createHash('sha256').update(fs.readFileSync(file)).digest('hex'),hash)
      await page.goto(url+(name.includes('Demo')?'#brief':''))
      assert.match(await page.title(),/v1\.1.*设计基线$/)
      const metadata = await page.evaluate(()=>({
        ids:[...document.querySelectorAll('[id]')].map(n=>n.id),
        refs:[...document.querySelectorAll('a[href]')].map(a=>a.href).filter(a=>a.startsWith('file:'))
      }))
      assert.equal(metadata.ids.length,new Set(metadata.ids).size)
      links.set(url,metadata)
      summary[name]={hash,links:metadata.refs.length}
      if (name.includes('Demo')) {
        const plots = page.locator('#rbStage .rbPlot svg circle title')
        await plots.first().waitFor({state:'attached'})
        const titles = await plots.allTextContents()
        assert.ok(titles.length>0)
        for (const title of titles) assert.match(title,/^#\d+\s+\d+ ∶ \d+$/u)
        tips=titles.length
      }
    }
    for (const {refs} of links.values()) {
      for (const href of refs) {
        const [doc,fragment] = href.split('#')
        assert.ok(links.has(doc),'unknown target page')
        if (fragment) assert.ok(links.get(doc).ids.includes(decodeURIComponent(fragment)),fragment)
      }
    }
    assert.equal(links.size,3)
    assert.deepEqual(errors,[])
    console.log(JSON.stringify({summary,tips,errors},null,2))
  } finally { await browser.close() }
}
main().catch(error=>{console.error(error);process.exitCode=1})

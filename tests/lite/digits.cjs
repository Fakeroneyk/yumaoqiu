// TEST-263. Recreate the original Windows samples independently of browser templates.
'use strict'
const assert = require('node:assert/strict')
const path = require('node:path')
const {execFileSync} = require('node:child_process')
const {chromium} = require('playwright')

const scores = ['0 : 0','1 : 0','12 : 10','12 : 11','20 : 20','21 : 20','22 : 20','29 : 29','30 : 29']
const sizes = [18,36,60]
function windowsSamples() {
  const draw = `
    $ErrorActionPreference = 'Stop'
    Add-Type -AssemblyName System.Drawing
    foreach ($px in ${sizes.join(',')}) {
      $font = [Drawing.Font]::new('Segoe UI',$px,[Drawing.FontStyle]::Bold,[Drawing.GraphicsUnit]::Pixel)
      foreach ($score in '${scores.join("','")}') {
        $bmp = [Drawing.Bitmap]::new(320,96)
        $g = [Drawing.Graphics]::FromImage($bmp)
        $g.Clear([Drawing.Color]::Black)
        $g.DrawString($score,$font,[Drawing.Brushes]::White,8,6)
        $stream = [IO.MemoryStream]::new()
        $bmp.Save($stream,[Drawing.Imaging.ImageFormat]::Png)
        [Convert]::ToBase64String($stream.ToArray())
        $stream.Dispose()
        $g.Dispose()
        $bmp.Dispose()
      }
      $font.Dispose()
    }`
  const ps = path.join(process.env.SystemRoot,'System32/WindowsPowerShell/v1.0/powershell.exe')
  const output = execFileSync(ps,['-NoProfile','-NonInteractive','-Command',draw],
    {encoding:'utf8',windowsHide:true,timeout:30000})
  const images = output.trim().split(/\r?\n/)
  assert.equal(images.length,scores.length * sizes.length)
  return images
}

async function run() {
  const browser = await chromium.launch({channel:'msedge',headless:true,
    args:['--disable-background-networking','--disable-sync','--host-resolver-rules=MAP * ~NOTFOUND']})
  try {
    const page = await browser.newPage({offline:true,serviceWorkers:'block'})
    const requests = []
    await page.route('**/*',route => { requests.push(route.request().url()); return route.abort() })
    await page.addScriptTag({path:path.join(__dirname,'../../components/rl_lite/digits.js')})
    const results = await page.evaluate(async ({images,scores,sizes}) => {
      const {read} = RallyDigits
      const canvas = document.createElement('canvas')
      canvas.width = 320
      canvas.height = 96
      const ctx = canvas.getContext('2d',{willReadFrequently:true})
      const pixels = () => ctx.getImageData(0,0,320,96)
      const rows = []
      function check(label,expected,input) {
        const result = read(input)
        rows.push({label, expected, result})
      }
      function draw(text,px,negative = false) {
        ctx.fillStyle = negative ? 'white' : 'black'
        ctx.fillRect(0,0,320,96)
        ctx.fillStyle = negative ? 'black' : 'white'
        ctx.font = 'bold ' + px + 'px "Segoe UI"'
        ctx.fillText(text,10,70)
        return pixels()
      }
      for (const px of sizes) {
        for (const score of scores) {
          const bytes = Uint8Array.from(atob(images.shift()),c=>c.charCodeAt(0))
          const bitmap = await createImageBitmap(new Blob([bytes],{type:'image/png'}))
          ctx.drawImage(bitmap,0,0)
          bitmap.close()
          check('Windows '+px+' '+score,score.split(':').map(Number),pixels())
        }
        for (const score of [...scores,'0 : 1','2 : 0','3 : 4','15 : 16','7 : 8','9 : 10','11 : 9']) {
          for (const invert of [false,true]) {
            const text = invert ? score : score.replaceAll(' ','')
            check('Canvas '+px+' '+text,score.split(':').map(Number),draw(text,px,invert))
          }
        }
      }
      for (const bad of ['',':','1:',':1','1 1','1.1','2 - 3','12:3:4','0::1','123:4','31:0','8:33','99:10',
        'A:B','B:1','S:1','1:Z','O:1','2;1']) {
        check('invalid '+bad,null,draw(bad,36))
      }
      draw('2:1',36)
      check('cut side',null,ctx.getImageData(17,0,303,96))
      check('cut top',null,ctx.getImageData(0,50,320,46))
      check('cut bottom',null,ctx.getImageData(0,0,320,63))
      ctx.fillStyle = 'black'
      ctx.fillRect(0,54,320,8)
      check('occlusion',null,pixels())
      draw('8:1',36)
      ctx.fillStyle = 'black'
      ctx.fillRect(12,40,6,17)
      check('part of upper loop missing',null,pixels())
      ctx.filter = 'blur(3px)'
      check('blur',null,draw('0:1',36))
      ctx.filter = 'none'
      draw('0:1',36)
      ctx.fillStyle = 'rgba(0,0,0,.8)'
      ctx.fillRect(0,0,320,96)
      check('low contrast',null,pixels())
      // Retain a valid, opaque score so only the dimension limit rejects it.
      const valid = draw('0:1',36)
      for (const [w,h] of [[961,96],[320,361]]) {
        const large = new ImageData(w,h)
        for (let p = 3; p < large.data.length; p += 4) large.data[p] = 255
        for (let y = 0; y < valid.height; y++) {
          const offset = y * valid.width * 4
          large.data.set(valid.data.subarray(offset,offset+valid.width*4),y*w*4)
        }
        check('oversized '+w+'x'+h,null,large)
      }
      check('missing',null,null)
      return rows
    },{images:windowsSamples(),sizes,scores})
    for (const kind of ['Windows','Canvas','negative']) {
      const runs = results.filter(r => kind === 'negative' ? r.expected === null : r.label.startsWith(kind))
      const failures = runs.filter(r => JSON.stringify(r.expected) !== JSON.stringify(r.result))
      console.log(kind,runs.length-failures.length,'/',runs.length,failures)
    }
    assert.deepEqual(requests,[])
    for (const r of results) assert.deepEqual(r.result,r.expected,r.label)
  } finally { await browser.close() }
}
run().catch(error => { console.error(error); process.exitCode = 1 })

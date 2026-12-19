'use strict'
// Synthetic DOM and host transport, production app.js untouched. Never start a browser.
const fs = require('node:fs')
const vm = require('node:vm')
const assert = require('node:assert/strict')
const selected = JSON.parse(fs.readFileSync(0,'utf8'))
const context = new Map()
const sent = []
const events = {}
const nil = () => {}
function el(key) {
  if (!context.has(key)) {
    const node = {
      classList:{remove:nil,toggle:nil}, disabled:false, dataset:{}, open:false,
      events:{}, setAttribute:nil, toggleAttribute:nil, replaceChildren:nil, append:nil,
      showModal(){this.open=true}, close(){this.open=false}, contains:()=>false,
      scrollIntoView:nil, focus:nil, addEventListener(n, f){ this.events[n]=f },
      querySelector(selector) {
        if (selector === 'template') return null
        if (selector === 'input:checked') return el('#managed')
        if (selector === 'input[value=managed]') return el('#managed')
        return el(key+' '+selector)
      }
    }
    context.set(key, node)
  }
  return context.get(key)
}
el('#managed').value = 'managed'
const window = {chrome:{webview:{addEventListener:(n,f)=>events[n]=f, postMessage:x=>sent.push(x)}}}
window.top = window
vm.runInNewContext(fs.readFileSync(process.argv[2], 'utf8'), {
  window, document:{querySelector:el,getElementById:id=>el('#'+id)}, clearTimeout, setTimeout,
  location:{href:'https://studio.invalid/'}
}, {timeout:1500})
function reply(data){ events.message({data}) }
reply({id:'qa0',ok:true,rev:0,result:{archive:'a'.repeat(32),readOnly:false,recordings:0}})
reply({type:'privacy',enabled:true,generation:1,canRelax:true,pending:false,saved:true,notice:'ready'})
reply({type:'library',rev:0,offset:0,recordings:0,rows:[]})
assert.equal(el('#importPick').disabled,false)
el('#importPick').events.click()
assert.deepEqual(sent,['archive.status','ui.ready','library.pick'])
reply({type:'import',seq:1,state:'selected',mode:'managed',phase:'',done:0,total:0,hint:'',
  ...selected, name:Buffer.from(selected.name,'base64').toString('utf8')})
assert.equal(el('#importDialog').open,true)
assert.equal(el('#managed').checked,true)
const start = el('#importStart')
const disabled = start.disabled
const message = el('#spaceNote').textContent
const warning = !el('#spaceError').hidden
start.events.click() // exercise the app's own guard even when the button is disabled
assert.equal(sent.includes('library.import:managed'),!disabled)
assert.equal(warning, disabled)
process.stdout.write(JSON.stringify({disabled,warning,message,command:sent.at(-1)}))

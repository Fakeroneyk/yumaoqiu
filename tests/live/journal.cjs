// TEST-323. Test only artificial observations and in-memory files.
'use strict'
const {test}=require('node:test')
const assert=require('node:assert/strict')
const {createHash}=require('node:crypto')
require('../../components/rl_live/notes.js')
const {capture,valid,encode,decode,report}=globalThis.RallyNotes
const sha=s=>createHash('sha256').update(s).digest('hex')
const video=sha('sample A'), end=2700
const event={from:900,t:1250,side:'left',title:'举拍线索',summary:'左肘 45° → 130°',
  samples:[{pose:[.46,.23]}],note:'not included'}
const saved={...capture(2222,event),text:'先举拍\n再收回 <a>'}
const manual={...capture(2200,null),text:'等球'}

test('manual and action records keep only the original observation and time',()=>{
  assert.equal(saved.t,event.t)
  assert.equal(saved.from,event.from)
  assert.equal(saved.action.summary,event.summary)
  assert.equal(manual.t,manual.from)
  assert.equal(manual.action,null)
  assert.notEqual(saved.id,manual.id)
  const source=structuredClone(event), record=capture(1,source)
  source.summary='change'
  assert.deepEqual(record.action,saved.action)
  assert.doesNotMatch(JSON.stringify(record),/pose|samples|included/)
  assert(valid(saved,end))
  assert(valid(manual,end))
})
test('stored times, keys, angle and hand must match the observation',()=>{
  for(const change of [{t:0},{t:1250.1},{t:2701},{from:null},{from:0},{from:1151},{from:-1},
    {t:NaN},{from:Infinity},{id:'0'},{tag:0},{action:null},{text:0},{text:''},{text:'   '},
    {text:'x'.repeat(1001)},{text:'a\0b'},{text:'\uD800'}])
    assert.equal(valid({...saved,...change},end),false,JSON.stringify(change))
  for(const change of [{side:'right'},{title:'跨步线索'},{title:'test'},{title:['举拍线索']},
    {summary:'左肘 0° → 181°'},{summary:'左肘 51° → 0°\n'},{summary:123},{samples:[]}]){
    assert.equal(valid({...saved,action:{...saved.action,...change}},end),false,JSON.stringify(change))
  }
  assert(valid({...manual,text:'🟢'.repeat(500)},end))
  assert(valid({...saved,action:{title:'跨步线索',side:'right',summary:'右膝 180° → 0°'}},end))
})
test('report shows latest text, time, camera warning and no private data',()=>{
  const txt=report([saved,manual])
  for(const value of ['00:01.250','举拍线索','左肘','机位','等球',saved.text]) assert(txt.includes(value))
  assert(!txt.includes(saved.id))
})

test('only exact original content can restore the complete book, including whitespace',async()=>{
  const list=[saved,{...manual,text:' 训练   \n\n'}]
  const data=await encode(list,video,end)
  assert.deepEqual(await decode(data,video,end),list)
  assert.equal(JSON.parse(data).videoSha256,video)
  assert.ok(!data.includes('pose'))
  for(const invalid of [data.slice(1),data.replace('训练','修改'),data+'\n',
    '{"version":1,'+data.slice(1), '{}','null', 'x'.repeat(2100000)])
    await assert.rejects(decode(invalid,video,end))
  await assert.rejects(decode(data,sha('sample B'),end))
  await assert.rejects(decode(data,video,2199))
})
test('even checksummed records require correct structure and bounded data',async()=>{
  const book=JSON.parse(await encode([saved],video,end))
  delete book.checksum
  for(const change of [{notes:[]},{version:2},{extra:true},{videoSha256:7},{notes:'test'},
    {notes:[saved,saved]},{notes:[saved,null]},{notes:[{...manual,text:' '.repeat(999)}]},
    {notes:[{...manual,text:'bad\rbreak'}]},{notes:[{...manual,t:-1}]},{notes:[{...manual,id:[manual.id]}]},
    {notes:[{...manual,action:{title:'arbitrary'}}]}, {notes:[{...saved,samples:[]}]}]){
    const other={...book,...change}
    await assert.rejects(decode(JSON.stringify({...other,checksum:sha(JSON.stringify(other))}),video,end))
  }
  const full=Array.from({length:500},()=>({...capture(0,null),text:'羽'.repeat(1000)}))
  const file=await encode(full,video,end)
  assert(Buffer.byteLength(file)<2*1024*1024)
  assert.equal((await decode(file,video,end)).length,full.length)
  await assert.rejects(encode([...full,saved],video,end))
})

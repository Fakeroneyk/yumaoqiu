// TEST-341. Synthetic ISO BMFF tables. Media bytes are never decoded here.
'use strict'
const {test}=require('node:test')
const assert=require('node:assert/strict')
const path=require('node:path')
require(path.resolve(__dirname,'../../components/rl_live/frame-index.js'))
const {read}=RallyFrameIndex
const join=(...parts)=>Buffer.concat(parts)
const u=(...numbers)=>join(...numbers.map(n=>{
  const b=Buffer.alloc(4);b.writeUInt32BE(n>>>0);return b
}))
const wide=n=>u(Math.floor(n/4294967296),n)
const box=(name,...parts)=>{
  const data=join(...parts)
  return join(u(8+data.length),Buffer.from(name),data)
}
const full=(name,...parts)=>box(name,u(0),...parts)
const ftyp=box('ftyp',Buffer.from('isom'),u(512),Buffer.from('isom'))
const header=(tag,scale,duration,v1=false)=>v1?
  box(tag,u(1<<24),wide(0),wide(0),u(scale),wide(duration),u(0)):
  full(tag,u(0,0,scale,duration,0))
function movie(o={}) {
  const lengths=o.lengths||[3,3,3,3],count=lengths.length
  const offsets=o.offsets??[6,12,3,3],scale=o.scale??90
  const duration=lengths.reduce((a,b)=>a+b,0)
  const fileOffset=ftyp.length+8
  const times=o.times||lengths.flatMap(d=>[1,d])
  const ctts=offsets.length?box('ctts',u(o.signed?1<<24:0,offsets.length,...offsets.flatMap(d=>[1,d]))):Buffer.alloc(0)
  const sizes=o.fixed?full('stsz',u(4,count)):full('stsz',u(0,count,...lengths.map(()=>4)))
  const edits=o.edits??[[duration,6]]
  const elst=box('elst',u(o.v1?1<<24:0,edits.length),...edits.map(([d,t,speed])=>
    join(o.v1?join(wide(d),wide(t)):u(d,t),u(speed??65536))))
  const stts=full('stts',u(times.length/2,...times))
  const stbl=box('stbl',full('stsd',u(1),box('avc1',Buffer.alloc(78))),
    stts, o.repeat?stts:Buffer.alloc(0),ctts,sizes,
    full('stsc',u(1,1,o.perChunk??count,1)),
    o.v1?full('co64',u(1),wide(fileOffset)):full('stco',u(1,o.offset??fileOffset)))
  const video=box('trak',edits.length?box('edts',elst):Buffer.alloc(0),
    box('mdia',header('mdhd',scale,duration,o.v1),full('hdlr',u(0),Buffer.from('vide')),box('minf',stbl)))
  const audio=box('trak',box('mdia',full('hdlr',u(0),Buffer.from('soun'))))
  const moov=box('moov',header('mvhd',scale,duration+(edits[0]?.[1]===-1?edits[0][0]:0),o.v1),
    audio,video,o.two?video:Buffer.alloc(0),o.fragment?box('mvex'):Buffer.alloc(0))
  return join(ftyp,box('mdat',Buffer.alloc(4*count)),moov)
}
const load=o=>read(new Blob([movie(o)]))
for(const v1 of [true,false]) for(const fixed of [true,false]) {
  test('B frames, audio first, edit, wide fields '+[v1,fixed], async()=>{
    const a=await load({v1,fixed})
    assert(a instanceof Float64Array)
    assert.deepEqual([...a],[0,33333,66667,100000])
  })
}
test('signed offsets and no edit',async()=>{
  assert.deepEqual([...await load({signed:true,offsets:[0,6,-3,-3],edits:[]})],[0,33333,66667,100000])
})
test('nonzero start with leading empty edit',async()=>{
  for(const v1 of [true,false]) {
    const a=await load({v1,edits:[[9,-1],[12,6]]})
    assert.deepEqual([...a],[100000,133333,166667,200000])
  }
})
test('variable spacing, terminal long frame and single frame',async()=>{
  assert.deepEqual([...await load({lengths:[5,3,5,32],offsets:[],edits:[],scale:120})],[0,41667,66667,108333])
  assert.deepEqual([...await load({lengths:[1],offsets:[],edits:[]})],[0])
})
test('read skips a large media payload and avoids whole-file reads',async()=>{
  const src=movie(),loc=src.indexOf('mdat')-4
  const gap=64*1024*1024,head=src.subarray(0,loc+8)
  head.writeUInt32BE(gap+24,loc)
  let bytes=0
  const file={size:gap+src.length,slice(a,b){
    assert(a>=0 && b<=this.size && (a<head.length||a>=loc+24+gap))
    bytes+=b-a
    const data=a<head.length?join(head.subarray(a,b),Buffer.alloc(Math.max(0,b-head.length))):src.subarray(a-gap,b-gap)
    return new Blob([data])
  }}
  assert.equal((await read(file)).length,4)
  assert(bytes<2048)
})
for(const [key,opt] of Object.entries({
  duplicate:{repeat:true},secondTrack:{two:true},fragmented:{fragment:true},emptyRun:{times:[0,3]},
  noDuration:{times:[4,0]},shortRun:{times:[3,3]},oversize:{times:[0xffffffff,3]},
  shortComposition:{offsets:[6]},duplicatePTS:{offsets:[6,3,6,6]},negativePTS:{offsets:[0,0,0,0]},
  speed:{edits:[[12,6,0]]},multipleEdits:{edits:[[6,6],[6,12]]},truncatedEdit:{edits:[[3,6]]},
  badScale:{scale:0},wrongChunk:{offset:0},wrongCount:{perChunk:3},negativeStart:{edits:[[12,-2]]}
})) test('refuse '+key,async()=>assert.rejects(load(opt)))
test('invalid sizes, truncated metadata and runaway tables',async()=>{
  const raw=movie()
  for(const b of [raw.subarray(0,5),raw.subarray(0,-3),join(raw,box('moof')),
      join(u(1),Buffer.from('moov'),wide(2**53)),join(u(6),Buffer.from('free'))])
    await assert.rejects(read(new Blob([b])))
  for(const [key,off] of [['stts',8],['ctts',8],['stsz',12],['stco',8],['stsc',8],['elst',8]]){
    const b=Buffer.from(raw)
    b.writeUInt32BE(0xffffffff,b.indexOf(key)+off)
    await assert.rejects(read(new Blob([b])))
  }
})
test('every missing tail byte refuses rather than publishing a partial table',async()=>{
  const data=movie()
  for(let i=0;i<data.length;i++) await assert.rejects(read(new Blob([data.subarray(0,i)])))
})

for(const ticks of [3051,1587,1875]) {
  test('BUG-515 exact half microsecond rounded up '+ticks,async()=>{
    const times=await load({scale:48000,lengths:[ticks,4800-ticks],offsets:[],edits:[]})
    assert.equal(times[1],Math.ceil(ticks*1e6/48000))
  })
}
for(const ticks of [64007,64011,64021,64025]) {
  test('BUG-515 do not widen or shrink a display interval at '+ticks,async()=>{
    const args={scale:2000000,offsets:[],edits:[]}
    await assert.rejects(load({...args,lengths:[ticks,8,100000]}))
    const t=await load({...args,lengths:[ticks,10,100000]})
    assert.equal(t[2]-t[1],5)
  })
}

test('BUG-517 reject invalid movie or track headers, timing and unsupported handler version',async()=>{
  await assert.rejects(load({times:[4,9000],offsets:[],edits:[]}))
  await assert.rejects(load({edits:[[1000,6]]}))
  for(const key of ['mdhd','mvhd']) for(const v1 of [false,true]) {
    const file=movie({v1}),p=file.lastIndexOf(key)+(v1?28:20)
    if(v1) file.writeBigUInt64BE(2n**61n,p)
    else file.writeUInt32BE(1,p)
    await assert.rejects(read(new Blob([file])))
  }
  const file=movie()
  file[file.lastIndexOf('hdlr')+4]=255
  await assert.rejects(read(new Blob([file])))
})
test('BUG-517 support valid fractional duration rounded to the movie scale',async()=>{
  const file=movie({scale:90000,edits:[[1,6]]})
  const start=file.indexOf('mvhd')
  file.writeUInt32BE(1000,start+16)
  file.writeUInt32BE(1,start+20)
  assert.deepEqual([...await read(new Blob([file]))],[0,33,67,100])
})

test('BUG-519 worker reports an empty table for an unsupported clip',async()=>{
  class WorkerGlobalScope {
    postMessage(data) {this.answer=data}
  }
  const self=new WorkerGlobalScope()
  const source=require('node:fs').readFileSync(path.resolve(__dirname,'../../components/rl_live/frame-index.js'),'utf8')
  require('node:vm').runInNewContext(source,{self,WorkerGlobalScope})
  await self.onmessage({data:{file:new Blob([movie({fragment:true})])}})
  assert(ArrayBuffer.isView(self.answer))
  assert.equal(self.answer.length,0)
  await self.onmessage({data:{file:new Blob([movie()])}})
  assert.deepEqual([...self.answer],[0,33333,66667,100000])
})

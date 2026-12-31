// TEST-259. Only in-memory, synthetic, single-game drafts.
'use strict'

const assert = require('node:assert/strict')
const {test} = require('node:test')
const {createHash} = require('node:crypto')
require('../../components/rl_scorebook/ledger.js')
const legacyBook = globalThis.RallyBook
require('../../components/rl_lite/ledger.js')
const {create, apply, project, pack, unpack, text} = globalThis.RallyBook

const config = fields => ({title:'练习一', game:1, mode:'singles', target:21, initial:[0,0], ...fields})
const entry = (choice, fields) => ({choice, start:null, end:null, note:'', ...fields})
const add = (choice, fields) => ({type:'add', entry:entry(choice, fields)})
const insert = (choice, start, end) => ({type:'insert', entry:entry(choice, {start,end})})
const edit = (id, choice, fields) => ({type:'edit', id, entry:entry(choice, fields)})
const undo = {type:'undo'}
const redo = {type:'redo'}
const run = (draft, ...commands) => commands.reduce((b, cmd) => apply(b, b.ops.length, cmd), draft)
const record = (fields, ...commands) => run(create(config(fields)), ...commands)
const ids = draft => project(draft).rows.map(row => row.id)
const scores = draft => project(draft).rows.map(row => row.score)
const sha = data => createHash('sha256').update(data, 'utf8').digest('hex')
const encode = book => JSON.stringify({book, sha256:sha(JSON.stringify(book))})

test('TEST-259 在旧稿首、中、尾按时补球，原判和备注保留，一步撤销和重做', async () => {
  const before = legacyBook.apply(legacyBook.create(config()),0,add('A',{start:10,end:20,note:'原判'}))
  const legacy = await legacyBook.pack(legacyBook.apply(before,1,add('B',{start:30,end:40})))
  const old = await unpack(legacy)
  const middle = run(old, insert('pending',20,30))
  assert.deepEqual(ids(middle), [1,3,2])
  assert.deepEqual(scores(middle), [[1,0],[1,0],[1,1]])
  assert.equal(project(middle).pending, 1)
  assert.equal(middle.ops.length, 3)
  const back = await unpack(await pack(run(middle, undo)))
  assert.deepEqual(project(back).rows, project(old).rows)
  const restored = run(back, redo)
  assert.deepEqual(project(restored).rows, project(middle).rows)
  const all = run(restored, insert('B',0,10), insert('A',40,41), edit(3,'A',{start:21,end:29}))
  assert.deepEqual(ids(all), [6,1,3,2,7])
  assert.deepEqual(scores(all), [[0,1],[1,1],[2,1],[2,2],[3,2]])
  assert.match(text(all), /第 2 条　回合 #1　.*甲得分　甲∶乙 1∶1　备注 原判/)
  assert.deepEqual(await unpack(await pack(all)), all)
  assert.equal(await pack(old), legacy)
})

test('TEST-259 拒绝缺时刻、冲突、越界和无效历史，追加规则不变', async () => {
  const base = record({}, insert('A',10,20), insert('B',30,40))
  for (const [start,end] of [[null,null],[0,11],[10,20],[19,31],[20,31],[30,30],[41,40],[40,360000000]]) {
    assert.throws(() => run(base, insert('pending',start,end)))
  }
  assert.throws(() => run(base, add('pending',{start:20,end:30})))
  assert.throws(() => run(base, add('let'), insert('A',0,10)))
  assert.throws(() => run(base, {...insert('A',0,10), id:8}))
  const invalid = structuredClone(run(base, insert('A',0,10), undo))
  invalid.ops[2].action.entry.end = 11
  await assert.rejects(unpack(encode(invalid)), /重叠/)
  const many = structuredClone(create(config()))
  for (let i = 0; i < 255; i++) {
    many.ops.push({seq:i+1,parent:i,action:add('pending',{start:i+1,end:i+2})})
  }
  const full = run(many, insert('B',0,1))
  assert.equal(ids(full)[0], 256)
  assert.throws(() => run(full, insert('A',256,257)), /256/)
})

test('TEST-277 重发保留原发球方，改判、补入与撤销只影响当前决定', async () => {
  const letRow = {start:30,end:40,note:'场上干扰',server:'A'}
  const base = record({}, add('A',{start:0,end:10}), add('let',letRow), add('let',{...letRow,start:40,end:50}),
    add('replay',{start:50,end:60}), add('A',{start:60,end:70}))
  assert.deepEqual(scores(base),[[1,0],[1,0],[1,0],[1,0],[2,0]])
  const filled = run(base,insert('pending',10,20),edit(6,'B',{start:10,end:20}))
  assert.deepEqual(ids(filled),[1,6,2,3,4,5])
  assert.equal(project(filled).rows[2].server,'A')
  const adjusted = run(filled,edit(2,'let',{...letRow,start:20,server:'B'}))
  const replay = run(adjusted,edit(2,'replay',{start:20,end:40,note:letRow.note}))
  assert.equal(Object.hasOwn(project(replay).rows[2],'server'),false)
  assert.deepEqual(project(run(replay,undo)).rows,project(adjusted).rows)
  assert.deepEqual(project(run(replay,undo,redo)).rows,project(replay).rows)
  const restored = await unpack(await pack(adjusted))
  assert.deepEqual(project(restored).points,[2,1])
  assert.deepEqual(project(restored).rows.map(r=>r.server),[undefined,undefined,'B','A',undefined,undefined])
  assert.match(text(restored),/回合 #2.*重发.*乙方发球.*场上干扰/)
  const old = await legacyBook.pack(legacyBook.apply(legacyBook.create(config()),0,add('let')))
  assert.equal(await pack(await unpack(old)),old)
  assert.match(text(await unpack(old)),/原发球方待核/)
  assert.equal(project(record({initial:[20,18]},add('A'),add('let'),add('replay'))).after,1)
})

test('TEST-277 原发球方限重发，已撤销的异常分支也须拒绝', async () => {
  for (const server of [null,'','C',1,{},['A'],undefined]) {
    assert.throws(()=>record({},add('let',{server})))
  }
  for (const choice of ['pending','training','replay','A','B']) {
    assert.throws(()=>record({},add(choice,{server:'B'})))
  }
  const bad = structuredClone(record({},add('let',{server:'A'}),undo))
  bad.ops[0].action.entry.server = 'other'
  await assert.rejects(unpack(encode(bad)))
})

const split = (start, cut, end, id=null) => ({type:'split',id,start,cut,end})

test('TEST-279 一次插入两球、继续拆分、撤销与重开，高编号可改判', async () => {
  const old=record({},add('A',{start:0,end:1000,note:'第一球'}),add('let',{start:7000,end:9000,server:'B'}))
  const pair=run(old,split(1000,2500,7000))
  assert.deepEqual(ids(pair),[1,3,1027,2])
  const v=project(pair)
  assert.equal(v.pending,2)
  assert.deepEqual(v.points,[1,0])
  assert.deepEqual(v.rows.map(r=>[r.start,r.end]),[[0,1000],[1000,2500],[2500,7000],[7000,9000]])
  assert.equal(v.rows.at(-1).server,'B')
  const back=run(pair,undo)
  assert.deepEqual(project(back).rows,project(old).rows)
  assert.deepEqual(project(run(await unpack(await pack(back)),redo)).rows,v.rows)
  const again=run(pair,split(2500,5000,7000,1027),edit(1027,'B',{start:2500,end:5000,note:'第二球'}))
  assert.deepEqual(ids(again),[1,3,1027,4,2])
  assert.deepEqual(project(again).points,[1,1])
  assert.deepEqual(await unpack(await pack(again)),again)
  const branch=run(back,split(1500,2000,2500))
  assert.deepEqual(ids(branch),[1,5,1029,2])
  assert.equal(project(branch).canRedo,false)
})

test('TEST-279 拆已有待核保留左侧编号和原备注，拒绝覆盖与异常历史', async () => {
  const base=record({},add('pending',{start:1000,end:5000,note:'手录备注'}))
  const cmd=split(1000,2000,5000,1)
  const done=run(base,cmd)
  assert.deepEqual(ids(done),[1,2])
  assert.equal(project(done).rows[0].note,'手录备注')
  assert.deepEqual(project(run(done,undo)).rows,project(base).rows)
  for (const change of [{id:null},{id:'1'},{id:0},{id:2},{start:1100},{end:4900},{cut:1499},{cut:4501},
    {cut:2000.5},{start:-0},{end:360000000},{choice:'A'},{note:'覆盖'}]) {
    assert.throws(()=>run(base,{...cmd,...change}))
  }
  for (const choice of ['A','B','replay','let','training']) {
    assert.throws(()=>run(record({},add(choice,{start:1000,end:5000})),cmd))
  }
  assert.throws(()=>run(done,cmd))
  assert.throws(()=>record({},add('pending'),split(0,800,1600)))
  const invalid=structuredClone(run(done,undo))
  invalid.ops[1].action.cut=5000
  await assert.rejects(unpack(encode(invalid)))
})

test('TEST-279 行数和修订上限不允许半次写入', async () => {
  const draft=structuredClone(create(config()))
  for(let i=0;i<255;i++) {
    draft.ops.push({seq:i+1,parent:i,action:add('pending',{start:i*2000,end:i*2000+2000})})
  }
  const before=await pack(draft)
  assert.throws(()=>run(draft,split(510000,510500,511000)),/256/)
  assert.equal(await pack(draft),before)
  assert.equal(project(run(draft,split(0,500,2000,1))).rows.length,256)
  const last=structuredClone(create(config()))
  for(let i=0;i<1020;i+=2) {
    last.ops.push({seq:i+1,parent:i,action:add('A')},{seq:i+2,parent:i+1,action:undo})
  }
  const first=run(last,add('pending',{start:0,end:1500}))
  const latest=run(first,split(1500,2000,2500))
  assert.deepEqual(ids(latest),[1021,1022,2046])
  assert.deepEqual(project(run(latest,undo)).rows,project(first).rows)
  assert.throws(()=>run(latest,split(0,500,1500,1021)),/修订/)
  const left=run(latest,edit(1022,'A',{start:1500,end:2000}))
  assert.throws(()=>run(left,split(0,500,1500,1021)),/修订/)
  const final=run(left,edit(2046,'B',{start:2000,end:2500}))
  assert.deepEqual(project(final).points,[1,1])
  assert.throws(()=>run(final,undo),/1024/)
})

test('TEST-285 手动局末只能落在已记末条，可撤销、解除、保存并拒绝越界历史', async () => {
  const finish=end=>({type:'finish',end})
  const first=insert('A',10,20), last=insert('B',40,50)
  const start=record({},first,last)
  const locked=run(start,finish(50))
  const middle=run(locked,insert('pending',20,30))
  assert.equal(project(middle).finish,50)
  assert.deepEqual(ids(middle),[1,4,2])
  assert.deepEqual(project(middle).score,[1,1])
  assert.equal(project(await unpack(await pack(middle))).finish,50)
  assert.equal(project(run(locked,undo)).finish,null)
  assert.equal(project(run(locked,undo,redo)).finish,50)
  assert.equal(project(run(locked,finish(null),insert('B',50,60))).finish,null)
  assert.equal(project(run(locked,finish(null),undo)).finish,50)
  assert.equal(project(run(locked,undo,insert('B',50,60))).finish,null)
  for(const end of [null,undefined,20,49,51,-1,'50',50.5,NaN]) assert.throws(()=>run(start,finish(end)))
  assert.throws(()=>run(start,{...finish(50),extra:1}))
  assert.throws(()=>run(locked,finish(50)))
  assert.throws(()=>run(locked,edit(2,'A',{start:45,end:55})))
  assert.throws(()=>run(locked,add('let')))
  assert.throws(()=>run(locked,insert('B',50,60)))
  assert.throws(()=>run(record({},insert('pending',0,20)),finish(20)))
  const corrupt=structuredClone(run(locked,undo))
  corrupt.ops[2].action.end=60
  await assert.rejects(unpack(encode(corrupt)))
  const capped=structuredClone(start)
  for (let i=2;i<1022;i++) capped.ops.push({seq:i+1,parent:i,action:i%2?redo:undo})
  const final=run(capped,finish(50))
  assert.equal(project(run(final,undo)).finish,null)
  capped.ops.push({seq:1023,parent:1022,action:undo})
  assert.throws(()=>run(capped,finish(20)),/修订/)
})

test('TEST-285 候选时段独立于人工决定并随进度校验', async () => {
  const base=record({},insert('A',10,20),insert('A',60,70))
  const scanRanges=[[20,30],[40,50]]
  const next=await unpack(await pack({...base,scanRanges}))
  assert.deepEqual(next.scanRanges,scanRanges)
  assert.deepEqual(project(next).score,[2,0])
  assert.deepEqual(project(next).rows,project(base).rows)
  assert.equal(next.ops.length,2)
  for (const invalid of [[],null,[[0]],[[2,2]],[[1,0]],[[30,40],[20,25]],[[0,10],[9,11]],
    [[0,360000000]],[[0,'25']],[[1,3,4]],[[1,2.4]]]) {
    await assert.rejects(unpack(encode({...base,scanRanges:invalid})))
  }
})

test('TEST-287 本局起点可撤销，不改变原记录，不允许越界或覆盖已判', async () => {
  const begin = start=>({type:'begin',start})
  const a=record({},begin(1001))
  const b=run(a,insert('A',1100,1500),{type:'finish',end:1500})
  const c=run(b,begin(1100))
  const back=await unpack(await pack(run(c,begin(0),undo)))
  assert.equal(project(back).begin,1100)
  assert.equal(project(back).finish,1500)
  assert.equal(project(run(back,redo)).begin,0)
  assert.equal(project(run(c,undo)).begin,1001)
  assert.deepEqual(project(back).rows,project(b).rows)
  assert.equal(project(run(a,undo)).begin,0)
  assert.throws(()=>run(b,begin(1101)),/已有记录/)
  for (const op of [add('A'),add('let',{start:0,end:4}),insert('B',500,1300),
    {type:'split',id:null,start:400,cut:1000,end:1600}]) assert.throws(()=>run(a,op),/本局起点/)
  assert.throws(()=>run(b,edit(2,'pending',{start:1000,end:1250})),/本局起点/)
  assert.throws(()=>run(record({},add('pending')),begin(1)),/已有记录/)
  for (const t of [-1,0.2,360000000,null,'20',1001]) assert.throws(()=>run(a,begin(t)))
  const bad=JSON.parse(JSON.stringify(back))
  bad.ops[0].action.start=1101
  await assert.rejects(unpack(encode(bad)))
  assert.throws(()=>run(a,begin(1001)))
})

test('TEST-301 先选任一端，保存、改动、撤销和解除不改变已记球', async () => {
  const limit=end=>({type:'limit',end})
  const begin=start=>({type:'begin',start})
  const a=record({},limit(9000),begin(250),insert('A',250,5000),insert('let',5000,8000))
  const b=run(a,limit(8000))
  const back=await unpack(await pack(b))
  assert.equal(project(back).limit,8000)
  assert.equal(project(back).finish,null)
  assert.equal(project(back).begin,250)
  assert.deepEqual(project(back).score,[1,0])
  assert.deepEqual(project(run(back,undo)).rows,project(b).rows)
  assert.equal(project(run(back,undo)).limit,9000)
  assert.equal(project(run(back,undo,redo)).limit,8000)
  assert.equal(project(run(back,limit(11000))).limit,11000)
  assert.equal(project(run(back,limit(null))).limit,null)
  assert.equal(project(run(back,limit(null),undo)).limit,8000)
  assert.equal(project(run(back,undo,limit(9001))).canRedo,false)
  assert.match(text(back),/本局终点.*00:08/)
  const only=record({},begin(250),limit(9000))
  assert.equal(project(await unpack(await pack(only))).limit,9000)
  assert.deepEqual(project(only).rows,[])
  assert.equal(project(run(only,begin(0))).limit,9000)
  assert.throws(()=>run(only,begin(9000)))
  assert.throws(()=>run(only,limit(250)))
  assert.throws(()=>run(only,limit(249)))
  assert.throws(()=>run(only,limit(9000)))
  assert.throws(()=>run(back,limit(7999)),/已有记录/)
  assert.throws(()=>run(back,edit(4,'B',{start:5000,end:8001})))
  assert.throws(()=>run(back,insert('A',8000,9000)))
  assert.throws(()=>run(back,{type:'finish',end:8000}))
  assert.throws(()=>run(back,{type:'finish',end:null}))
  const closed=run(back,limit(null),{type:'finish',end:8000})
  assert.throws(()=>run(closed,limit(8500)))
  assert.equal(project(run(closed,{type:'finish',end:null},limit(8500))).limit,8500)
})

test('TEST-301 进度边界与历史操作均须通过检查', async () => {
  const limit=end=>({type:'limit',end})
  for (const end of [-1,0,0.5,'10',false,null,NaN,Infinity,360000000]) assert.throws(()=>record({},limit(end)))
  assert.throws(()=>record({},{...limit(20),extra:true}))
  assert.throws(()=>record({},add('A'),limit(200)))
  assert.throws(()=>record({},limit(200),add('pending')))
  for (const side of ['A','B','pending','replay','let']) {
    assert.throws(()=>record({},insert(side,0,200),limit(199)))
    assert.throws(()=>record({},limit(199),insert(side,0,200)))
  }
  const damaged=structuredClone(record({},insert('pending',0,200),limit(201),undo))
  damaged.ops[1].action.end=199
  await assert.rejects(unpack(encode(damaged)))
  const capped=structuredClone(record({},insert('A',0,20),insert('B',20,50)))
  for (let i=2;i<1022;i++) capped.ops.push({seq:i+1,parent:i,action:i%2?redo:undo})
  assert.equal(project(run(capped,limit(50),undo)).limit,null)
  capped.ops.push({seq:1023,parent:1022,action:undo})
  assert.throws(()=>run(capped,limit(50)),/修订/)
})

test('TEST-305 续局的起点下限不依赖可撤销的修订', async () => {
  const begin = start=>({type:'begin',start})
  const base = {previousEnd:124600}
  const draft = create(config(base))
  const v = project(draft)
  assert.equal(v.begin,124600)
  assert.equal(v.canUndo,false)
  assert.deepEqual(v.points,[0,0])
  for (const cmd of [undo,begin(0),begin(124599),{type:'limit',end:124600},add('let')]) {
    assert.throws(()=>run(draft,cmd))
  }
  for (const side of ['A','B','pending','replay','let']) {
    assert.throws(()=>run(draft,insert(side,124599,124601)))
    const scored=run(draft,insert(side,124600,124601))
    assert.throws(()=>run(scored,edit(1,side,{start:124599,end:124601})))
    assert.equal(project(run(scored,undo)).begin,124600)
  }
  const later=run(draft,begin(200000),begin(124600),undo)
  assert.equal(project(later).begin,200000)
  assert.equal(project(run(later,redo)).begin,124600)
  const restored=await unpack(await pack({...later,scanRanges:[[124600,124620]]}))
  assert.equal(project(run(restored,undo)).begin,124600)
  assert.throws(()=>run(restored,begin(1)))
})

test('TEST-305 越过上一局的候选、隐藏分支和无效下限均拒绝', async () => {
  for (const previousEnd of [-1,0,1.2,NaN,Infinity,359999999,360000000,'1',null,false,undefined]) {
    assert.throws(()=>create(config({previousEnd})))
  }
  for (const previousEnd of [1,359999998]) {
    const draft = create(config({previousEnd}))
    const valid = run(draft,insert('A',previousEnd,previousEnd+1))
    assert.equal(project(await unpack(await pack(valid))).begin,previousEnd)
    await assert.rejects(pack({...draft,scanRanges:[[previousEnd-1,previousEnd+1]]}))
  }
  const old=record({},insert('A',0,1000),undo)
  const damaged=structuredClone(old)
  damaged.base.previousEnd=1
  await assert.rejects(unpack(encode(damaged)))
  assert.equal(await pack(await unpack(encode(old))),encode(old))
})

test('TEST-305 不能通过配置修订移动、删除或添加上局边界', async () => {
  const revise = fields=>({type:'config',config:config({mode:'doubles',...fields})})
  const draft = create(config({previousEnd:124600}))
  for (const patch of [{},{previousEnd:1},{previousEnd:124601}]) {
    assert.throws(()=>run(draft,revise(patch)),/上一局/)
  }
  assert.throws(()=>record({},revise({previousEnd:1})),/上一局/)
  const changed=run(draft,revise({previousEnd:124600}),undo)
  assert.equal(project(run(changed,redo)).config.mode,'doubles')
  const hidden=structuredClone(changed)
  delete hidden.ops[0].action.config.previousEnd
  await assert.rejects(unpack(encode(hidden)),/上一局/)
})

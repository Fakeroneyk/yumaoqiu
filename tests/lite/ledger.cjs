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

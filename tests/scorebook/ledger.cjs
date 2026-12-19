// TEST-112A s01–06. Only in-memory, synthetic, single-game drafts.
'use strict'

const assert = require('node:assert/strict')
const {test} = require('node:test')
const {createHash} = require('node:crypto')
require('../../components/rl_scorebook/ledger.js')
const {create, apply, project, pack, unpack, text, clock} = globalThis.RallyBook

const config = fields => ({title:'练习一', game:1, mode:'singles', target:21, initial:[0,0], ...fields})
const entry = (choice, fields) => ({choice, start:null, end:null, note:'', ...fields})
const add = (choice, fields) => ({type:'add', entry:entry(choice, fields)})
const edit = (id, choice, fields) => ({type:'edit', id, entry:entry(choice, fields)})
const move = (id, delta) => ({type:'move', id, delta})
const setup = fields => ({type:'config', config:config(fields)})
const undo = {type:'undo'}
const redo = {type:'redo'}
const run = (draft, ...commands) => commands.reduce((b, cmd) => apply(b, b.ops.length, cmd), draft)
const record = (fields, ...commands) => run(create(config(fields)), ...commands)
const ids = draft => project(draft).rows.map(row => row.id)
const scores = draft => project(draft).rows.map(row => row.score)
const sha = data => createHash('sha256').update(data, 'utf8').digest('hex')
const encode = book => JSON.stringify({book, sha256:sha(JSON.stringify(book))})

test('s01 局中起分单列，单打双打共用甲乙记分，工作稿相互隔离', () => {
  const keys = new Set()
  for (const mode of ['singles', 'doubles', 'unknown']) {
    const base = config({mode, initial:[13,11]})
    const blank = create(base)
    assert.match(blank.id, /^[0-9a-f]{32}$/)
    keys.add(blank.id)
    assert.deepEqual(blank, {schema:1, id:blank.id, base, ops:[]})
    assert.deepEqual(project(blank), {
      rev:0, config:base, rows:[], score:[13,11], points:[0,0], pending:0, untimed:0,
      terminal:null, after:0, change:null, canUndo:false, canRedo:false
    })
    const draft = run(blank, add('B'), add('A'))
    assert.equal(draft.id, blank.id)
    assert.deepEqual(scores(draft), [[13,12],[14,12]])
    assert.deepEqual(project(draft).points, [1,1])
    assert.equal(blank.ops.length, 0)
  }
  assert.equal(keys.size, 3)
})

test('s01 缺规则或起分时保留逐分和新增，补录设置后可重算', () => {
  const missing = record({game:null, initial:null}, add('A'), add('pending'), add('A'))
  assert.deepEqual(scores(missing), [null, null, null])
  assert.equal(project(missing).score, null)
  assert.deepEqual(project(missing).points, [2,0])
  assert.match(text(missing), /起分未知/)
  const unknown = run(missing, setup({target:null, initial:[20,20]}))
  assert.deepEqual(scores(unknown), [[21,20],[21,20],[22,20]])
  assert.equal(project(unknown).terminal, null)
  assert.equal(project(unknown).change, null)
  const known = run(unknown, setup({initial:[20,20]}))
  assert.equal(project(known).terminal, 3)
  assert.equal(project(known).pending, 1)
  assert.deepEqual(project(run(known, undo)).config, project(unknown).config)
})

test('s01 设置拒绝越界、隐式转换、多余或缺失字段及稀疏起分', () => {
  const bad = [
    {game:0}, {game:4}, {game:'3'}, {game:true}, {mode:'mixed'}, {mode:'constructor'},
    {mode:null}, {target:20}, {target:'21'}, {target:false}, {initial:0}, {initial:[]},
    {initial:[0,1,2]}, {initial:Array(2)}, {initial:[-1,0]}, {initial:[0,31],target:null},
    {initial:[0,1.2]}, {initial:[false,0]}, {initial:['2',1]}, {initial:[NaN,0]},
    {initial:[0,Infinity]}, {winner:'A'}, {title:''}, {title:2}, {title:'球'.repeat(49)}
  ]
  const empty = create(config())
  for (const fields of bad) {
    assert.throws(() => create(config(fields)))
    assert.throws(() => run(empty, setup(fields)))
  }
  for (const key of Object.keys(config())) {
    const incomplete = config()
    delete incomplete[key]
    assert.throws(() => create(incomplete))
  }
  assert.deepEqual(project(record({target:null, initial:[30,30]})).score, [30,30])
})

test('s02 两套预设全部 0–30 起分和下一分，含延长与封顶', () => {
  // Enumerate the set of playable scores directly. Beyond the normal
  // square only ties and one-point differences below the cap are playable.
  for (const [target, cap] of [[15,21], [21,30]]) {
    const playable = new Set()
    for (let a = 0; a < target; a++) {
      for (let b = 0; b < target; b++) playable.add([a,b].join('/'))
    }
    for (let n = target; n < cap; n++) {
      playable.add([n,n].join('/'))
      playable.add([n,n-1].join('/'))
      playable.add([n-1,n].join('/'))
    }
    for (let a = 0; a <= 30; a++) {
      for (let b = 0; b <= 30; b++) {
        const base = config({target, initial:[a,b]})
        const label = target + ' 分制起分 ' + a + '∶' + b
        if (!playable.has([a,b].join('/'))) {
          assert.throws(() => create(base), label)
          continue
        }
        const draft = create(base)
        for (const [choice, score] of [['A',[a+1,b]], ['B',[a,b+1]]]) {
          const view = project(run(draft, add(choice)))
          assert.deepEqual(view.score, score, label)
          assert.equal(view.terminal, playable.has(score.join('/')) ? null : 1, label)
        }
      }
    }
  }
})

test('s02 延长局的重发、重播、训练、待核及局末冲突逐项区分', () => {
  for (const target of [15, 21]) {
    const tie = target - 1
    const draft = record({target, initial:[tie,tie]},
      add('let'), add('A'), add('replay'), add('training'), add('pending'), add('A'))
    const view = project(draft)
    assert.deepEqual(scores(draft), [
      [tie,tie], [target,tie], [target,tie], [target,tie], [target,tie], [target+1,tie]
    ])
    assert.equal(view.terminal, 6)
    assert.equal(view.after, 0)
    assert.equal(view.pending, 1)
    const extra = run(draft, add('training'), add('replay'), add('pending'), add('let'), add('B'), add('A'))
    assert.equal(project(extra).after, 3)
    assert.equal(project(extra).terminal, 6)
    assert.deepEqual(project(extra).score, [target+2,target])
    assert.equal(project(extra).pending, 2)
    assert.match(text(extra), /局末后仍有 3 条/)
    assert.match(text(extra), /待核 2 条/)
  }
})

test('s02 决胜局只提示首次换边，改判后提示跟随回合 ID', () => {
  for (const [target, mid] of [[15,8], [21,11]]) {
    const base = {target, game:3, initial:[mid-1,mid-1]}
    const draft = record(base, add('let'), add('B'), add('A'), add('B'))
    assert.equal(project(draft).change, 2)
    assert.deepEqual(scores(draft), [[mid-1,mid-1], [mid-1,mid], [mid,mid], [mid,mid+1]])
    assert.equal(project(run(draft, edit(2,'pending'))).change, 3)
    for (const game of [null, 1, 2]) {
      assert.equal(project(run(draft, setup({...base, game}))).change, null)
    }
    for (const fields of [{initial:[mid,0]}, {initial:[0,mid+1]}, {initial:null}, {target:null}]) {
      assert.equal(project(run(draft, setup({...base,...fields}))).change, null)
    }
  }
})

test('s03 改判、改训练和跳过重播按原 ID 顺推，未提交预览不改旧稿', () => {
  const draft = record({initial:[19,18]}, add('A'), add('A'), add('B'))
  const before = structuredClone(draft)
  const corrected = run(draft, edit(1,'B',{note:'改判'}))
  assert.deepEqual(scores(corrected), [[19,19],[20,19],[20,20]])
  assert.equal(project(corrected).terminal, null)
  assert.deepEqual(ids(corrected), [1,2,3])
  for (const choice of ['training', 'replay', 'pending', 'let']) {
    const changed = run(corrected, edit(1,choice))
    assert.deepEqual(scores(changed), [[19,18],[20,18],[20,19]])
    assert.equal(project(changed).pending, Number(choice === 'pending'))
    assert.deepEqual(changed.ops[3], {seq:4, parent:3, action:edit(1,'B',{note:'改判'})})
    assert.deepEqual(project(run(changed, undo)).rows, project(corrected).rows)
  }
  assert.deepEqual(draft, before)
  assert.equal(project(draft).terminal, 2)
  assert.equal(project(draft).after, 1)
})

test('s03 同侧互换仍能区分身份，撤销后分叉不复用旧号', async () => {
  const pair = record({}, add('A'), add('A'))
  const swapped = run(pair, move(2,-1))
  assert.deepEqual(ids(swapped), [2,1])
  assert.deepEqual(scores(swapped), scores(pair))
  assert.deepEqual(ids(run(swapped, move(2,1))), [1,2])
  const reopened = await unpack(await pack(run(swapped, undo, undo)))
  assert.deepEqual(ids(reopened), [1])
  assert.equal(project(reopened).canRedo, true)
  assert.deepEqual(ids(run(reopened, redo, redo)), [2,1])
  const branched = run(reopened, add('B'))
  assert.deepEqual(ids(branched), [1,6])
  assert.deepEqual(branched.ops.slice(0,3), swapped.ops)
  assert.equal(project(branched).canRedo, false)
  assert.throws(() => run(branched, redo))
  assert.throws(() => run(branched, edit(2,'B')))
  assert.deepEqual(await unpack(await pack(branched)), branched)
  const reversed = run(branched, undo, undo)
  assert.equal(project(reversed).canUndo, false)
  assert.deepEqual(ids(reversed), [])
  assert.throws(() => run(reversed, undo))
})

test('s03 无变化、错号、越界、过期修订与重提全部拒绝', () => {
  const base = record({}, add('A'), add('B'))
  const old = structuredClone(base)
  for (const rev of [-1, 0, 1, 3, '2', 2.1, false, null, undefined, NaN]) {
    assert.throws(() => apply(base, rev, add('B')))
  }
  for (const command of [
    move(1,-1), move(2,1), move(0,1), move(1,2), move(2,0), move(1,true),
    move('1',1), edit(99,'B'), edit(1,'A'), edit(true,'B'), setup({}), redo,
    {...undo, id:1}, {type:'delete', id:2}, {}, null
  ]) assert.throws(() => run(base, command))
  const changed = apply(base, 2, add('A'))
  assert.throws(() => apply(changed, 2, add('A')))
  assert.deepEqual(base, old)
  assert.deepEqual(ids(changed), [1,2,3])
})

test('s04 毫秒边界、跨空白行重叠和倒序，编辑移动不能破坏其余区间', () => {
  const last = 359999999
  const draft = record({}, add('A',{start:0,end:1}), add('B'),
    add('let',{start:1,end:2}), add('replay',{start:last-1,end:last}))
  assert.equal(project(draft).untimed, 1)
  assert.throws(() => run(draft, move(3,1)))
  assert.throws(() => run(draft, move(1,1), move(1,1)))
  assert.throws(() => run(draft, edit(1,'A',{start:0,end:2})))
  assert.throws(() => run(draft, edit(2,'A',{start:0,end:1})))
  assert.throws(() => run(draft, edit(3,'A',{start:last-2,end:last})))
  assert.throws(() => run(draft, add('training',{start:100,end:200})))
  assert.deepEqual(ids(run(draft, move(2,1))), [1,3,2,4])
  for (const [start,end] of [
    [null,1], [0,null], [1,1], [5,4], [-1,0], [last,last+1], ['0',1],
    [false,1], [0,true], [0,1.1], [0,NaN], [0,Infinity], [0,2**53]
  ]) assert.throws(() => record({}, add('A',{start,end})))
  for (const [value,display] of [[null,''], [0,'0:00:00.000'], [1,'0:00:00.001'],
    [59999,'0:00:59.999'], [3600000,'1:00:00.000'], [last,'99:59:59.999']]) {
    assert.equal(clock(value), display)
  }
})

test('s04 单行文字按 UTF-16 检查，保留中文、尖括号与表情', () => {
  const title = '🏸'.repeat(24)
  const note = '<b>平抽Drive</b>🏸'.padEnd(120, '球')
  const draft = record({title}, add('A',{note}))
  assert.equal(project(draft).config.title, title)
  assert.equal(project(draft).rows[0].note, note)
  assert.throws(() => create(config({title:title+'x'})))
  assert.throws(() => run(draft, add('B',{note:note+'x'})))
  for (const bad of [' 前','后 ', '跨\n行','回\r车','中\t间','零\0值','左\u202e右','向\u2066右',
    '行\u2028分','段\u2029分','高\ud800位','低\udfff位', 0, {}, null]) {
    assert.throws(() => create(config({title:bad})))
    assert.throws(() => run(draft, add('A',{note:bad})))
  }
})

test('s05 逐分表按现序输出 ID、决定、时刻、缺口和暂记，历史备注不混入当前表', () => {
  const draft = record({mode:'doubles',game:2,initial:[13,11]},
    add('A',{note:'旧备注'}), add('B'), add('pending'), add('replay'), add('training'), add('let'),
    edit(1,'A',{note:'<快>🏸',start:1,end:2}), move(1,1))
  const summary = text(draft)
  for (const part of ['工作稿　'+draft.id, '修订 8', '练习一', '第 2 局', '双打', '21 分制',
    '起分 13∶11', '本稿新增 1∶1', '暂记比分 14∶12', '待核 1 条', '缺手录时刻 5 条']) {
    assert.ok(summary.includes(part), part)
  }
  assert.ok(!summary.includes('旧备注'))
  assert.deepEqual(summary.split(/\r?\n/).filter(line => /^第 \d+ 条/.test(line)), [
    '第 1 条　回合 #2　时刻未记　乙得分　甲∶乙 13∶12',
    '第 2 条　回合 #1　0:00:00.001 – 0:00:00.002　甲得分　甲∶乙 14∶12　备注 <快>🏸',
    '第 3 条　回合 #3　时刻未记　待核　甲∶乙 14∶12',
    '第 4 条　回合 #4　时刻未记　跳过重播　甲∶乙 14∶12',
    '第 5 条　回合 #5　时刻未记　训练　甲∶乙 14∶12',
    '第 6 条　回合 #6　时刻未记　重发　甲∶乙 14∶12'
  ])
})

test('s05 独立摘要和规范 UTF-8，重开后能继续改判、撤销和重做', async () => {
  const draft = record({title:'局次🏸'}, add('B',{note:'接发'}), edit(1,'let'), undo)
  const raw = await pack(draft)
  assert.equal(raw, encode(draft))
  const reopened = await unpack(new TextDecoder('utf-8',{fatal:true}).decode(Buffer.from(raw)))
  assert.deepEqual(reopened, draft)
  assert.equal(await pack(reopened), raw)
  assert.deepEqual(project(run(reopened, redo)).points, [0,0])
  const again = run(reopened, edit(1,'A'))
  assert.deepEqual(project(again).points, [1,0])
  assert.deepEqual(project(run(again, undo)).points, [0,1])
  assert.equal(await pack(draft), raw)
})

test('s05 非规范编码、重复字段、摘要不符和体积超限均拒绝', async () => {
  const draft = record({}, add('B'))
  const raw = await pack(draft)
  const {book,sha256} = JSON.parse(raw)
  for (const input of [
    null, {}, Buffer.from(raw), '', raw.slice(0,-1), raw+'\n', ' '+raw, '\ufeff'+raw,
    raw.replace('"seq":1','"seq":1.0'), raw.replace('"parent":0','"parent":-0'),
    raw.replace('练习一','\\u7ec3习一'), raw.replace('"schema":1','"schema":2,"schema":1'),
    raw.replace('"book":','"book":{},"book":'), raw.replace('练习一','练习二'),
    JSON.stringify({sha256,book}), JSON.stringify({book,sha256,extra:false}),
    JSON.stringify({book,sha256:'0'.repeat(64)}), JSON.stringify({book})
  ]) await assert.rejects(unpack(input))
  // Padding is valid JSON whitespace but fails the canonical encoding check.
  // One more byte must instead stop at the earlier, byte-based size guard.
  const limit = 2 ** 21
  const edge = raw + ' '.repeat(limit - Buffer.byteLength(raw, 'utf8'))
  assert.ok(edge.length + 1 < limit)
  assert.equal(Buffer.byteLength(edge, 'utf8'), limit)
  await assert.rejects(unpack(edge), /编码/)
  await assert.rejects(unpack(edge+' '), /2 MiB/)
  await assert.rejects(unpack(' '.repeat(limit + 1)), /2 MiB/)
  assert.equal(await pack(draft), raw)
})

test('s05 重算摘要不能掩盖损坏的历史，即使错误操作已撤销', async () => {
  const draft = record({}, add('A',{start:1,end:9}), add('let',{start:9,end:15}), undo, add('B'))
  const changes = [
    b => { b.schema = 2 }, b => { b.id = 'f'.repeat(31) }, b => { delete b.base.game },
    b => { b.base.initial = [21,0] }, b => { b.base.other = true }, b => { b.ops.splice(1,1) },
    b => { b.ops.reverse() }, b => { b.ops[1].seq = 1 }, b => { b.ops[1].parent = 0 },
    b => { b.ops[1].action.entry.start = 8 }, b => { b.ops[1].action.entry.choice = 'other' },
    b => { b.ops[1].action.entry.note = '\ud800' }, b => { b.ops[2].action = redo },
    b => { b.ops[3].action = edit(2,'B') }, b => { b.ops[3].action = move(1,-1) },
    b => { b.ops[3].action = edit(1,'A',{start:1,end:9}) },
    b => { b.ops[3].action = {type:'config',config:b.base} }
  ]
  for (const change of changes) {
    const invalid = structuredClone(draft)
    change(invalid)
    assert.throws(() => project(invalid))
    assert.throws(() => text(invalid))
    assert.throws(() => run(invalid, undo))
    await assert.rejects(pack(invalid))
    await assert.rejects(unpack(encode(invalid)))
  }
  assert.deepEqual(await unpack(encode(draft)), draft)
})

test('s06 非数据属性和伪装类型拒绝，不调用输入中的访问器', () => {
  let invoked = 0
  const trick = config()
  Object.defineProperty(trick, 'title', {enumerable:true, get() { invoked++; return '练习一' }})
  assert.throws(() => create(trick))
  assert.equal(invoked, 0)
  assert.throws(() => create(Object.create(config())))
  assert.throws(() => create({...config(), [Symbol('x')]:1}))
  assert.throws(() => create(config({initial:Object.assign([1,1], {extra:1})})))
  for (const bad of ['__proto__', 'constructor', 'toString', 'a', 1, true, ['A'], null]) {
    assert.throws(() => record({}, add(bad)))
  }
  const invalid = structuredClone(record({}, add('A')))
  delete invalid.ops[0]
  assert.throws(() => project(invalid))
})

test('s06 快照独立，导出等待时修改调用者对象不会改动工作稿', async () => {
  const settings = config()
  const command = add('A',{note:'第一版'})
  const draft = record(settings, command)
  const saved = structuredClone(draft)
  settings.initial[0] = 5
  command.entry.note = '第二版'
  assert.deepEqual(draft, saved)
  assert.throws(() => { draft.ops[0].action.entry.choice = 'B' })
  assert.throws(() => { project(draft).rows[0].score[0] = 9 })
  const pending = pack(saved)
  saved.ops[0].action.entry.choice = 'B'
  const [first, second] = await Promise.all([pending, pack(saved)])
  assert.equal(first, encode(draft))
  assert.equal(second, encode(saved))
  assert.deepEqual(await unpack(first), draft)
  assert.deepEqual(project(await unpack(second)).score, [0,1])
})

test('s06 正好 256 回合和 1024 步可重开，继续越限不丢记录', async () => {
  // Construct one journal directly to exercise replay without timing 1,024
  // unrelated full replays. Use public mutations on both sides of each limit.
  const initial = structuredClone(create(config()))
  const op = (parent, action) => ({seq:parent+1,parent,action})
  for (let i = 0; i < 255; i++) initial.ops.push(op(i,add('pending',{note:String(i)})))
  const full = run(initial, add('B'))
  assert.equal(project(full).rows.length, 256)
  assert.throws(() => run(full, add('A')))
  const branch = run(full, undo, add('A'))
  assert.equal(ids(branch).at(-1), 258)
  assert.deepEqual(project(branch).points, [1,0])
  const tooMany = structuredClone(full)
  tooMany.ops.push(op(256,add('let')))
  await assert.rejects(unpack(encode(tooMany)))
  const history = structuredClone(full)
  for (let i = 256; i < 1023; i++) history.ops.push(op(i,i%2 ? redo : undo))
  const limit = run(history, redo)
  const encoded = await pack(limit)
  const restored = await unpack(encoded)
  assert.deepEqual(restored, limit)
  assert.equal(project(restored).rev, 1024)
  assert.deepEqual(project(restored).rows, project(full).rows)
  assert.throws(() => run(restored, undo))
  const extra = structuredClone(restored)
  extra.ops.push(op(1024,undo))
  await assert.rejects(unpack(encode(extra)))
  assert.equal(await pack(restored), encoded)
})

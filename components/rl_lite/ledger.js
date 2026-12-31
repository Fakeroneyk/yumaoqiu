// Lite extends the signed TEST-112A ledger (d64d10ef7497) with timed
// inserts and splits. Keep the scorebook and playbook inputs unchanged.
// One game per workbook. All decisions are manual and all changes are appended.
;(() => {
  'use strict'

  const MAX_OPS = 1024
  // Schema 1 reserves 1..1024 for normal ids and 1025..2048 for
  // the second row created by the same revision. Never reuse an undone id.
  const SPLIT_OFFSET = 1024
  const MAX_ROWS = 256
  const MAX_TIME = 359999999
  const MAX_BYTES = 2 * 1024 * 1024
  const modes = {singles: '单打', doubles: '双打', unknown: '未确认'}
  const choices = {
    A: '甲得分', B: '乙得分', pending: '待核', let: '重发', replay: '跳过重播', training: '训练'
  }

  function check(ok, message = '工作稿格式不符，请检查原文件。') {
    if (!ok) throw new Error(message)
  }

  // Take copies of own data properties only. Getters, sparse arrays and fields
  // that would disappear during JSON encoding cannot enter the history.
  function field(object, key) {
    const descriptor = Object.getOwnPropertyDescriptor(object, key)
    check(descriptor && descriptor.enumerable && Object.hasOwn(descriptor, 'value'))
    return descriptor.value
  }

  function record(value, names) {
    check(value !== null && typeof value === 'object' && Object.getPrototypeOf(value) === Object.prototype)
    check(Reflect.ownKeys(value).length === names.length)
    const copy = {}
    for (const name of names) copy[name] = field(value, name)
    return copy
  }

  function list(value, limit) {
    check(Array.isArray(value) && Object.getPrototypeOf(value) === Array.prototype)
    const size = value.length
    check(size <= limit && Reflect.ownKeys(value).length === size + 1)
    return Array.from({length: size}, (_, i) => field(value, i))
  }

  // Only call this on rebuilt structures, never on a caller's input.
  function freeze(value) {
    if (value !== null && typeof value === 'object') {
      for (const child of Object.values(value)) freeze(child)
      Object.freeze(value)
    }
    return value
  }

  function natural(value, limit) {
    return Number.isSafeInteger(value) && value >= 0 && value <= limit && !Object.is(value, -0)
  }

  function line(s, limit) {
    return typeof s === 'string' && s.length <= limit && s === s.trim() &&
      !/[\p{Cc}\p{Cs}\p{Bidi_Control}\u2028\u2029\u206a-\u206f\ufeff]/u.test(s)
  }

  function finished([a, b], target) {
    if (target === null) return false
    const high = Math.max(a, b)
    return high >= (target === 21 ? 30 : 21) || (high >= target && Math.abs(a - b) >= 2)
  }

  function settings(input) {
    const fields = ['title', 'game', 'mode', 'target', 'initial']
    if (input && Object.hasOwn(input,'previousEnd')) fields.push('previousEnd')
    const config = record(input, fields)
    if (Object.hasOwn(config,'previousEnd')) {
      check(natural(config.previousEnd, MAX_TIME-1) && config.previousEnd > 0,
        '上一局的结束时间无效。')
    }
    const {title, game, mode, target, initial} = config
    check(line(title, 48) && title.length > 0, '请填写不超过 48 字的单行场次简称。')
    check([null, 1, 2, 3].includes(game), '请检查局次。')
    check(typeof mode === 'string' && Object.hasOwn(modes, mode), '请检查比赛类型。')
    check([null, 15, 21].includes(target), '请检查计分规则。')
    if (initial !== null) {
      const pair = list(initial, 2)
      check(pair.length === 2 && pair.every(n => natural(n, 30)), '双方起分须为 0 至 30 的整数。')
      check(!finished(pair, target), '按所选规则，起分已达到局末，请核对。')
      config.initial = pair
    }
    return config
  }

  function entry(input) {
    const keys = ['choice', 'start', 'end', 'note']
    // One original serving side for the entire let. Omit it when unknown
    // so earlier drafts retain their exact canonical encoding.
    if (input && Object.hasOwn(input, 'server')) keys.push('server')
    const row = record(input, keys)
    const {choice, start, end, note} = row
    check(typeof choice === 'string' && Object.hasOwn(choices, choice), '请选择回合决定。')
    if (Object.hasOwn(row, 'server')) {
      check(choice === 'let' && (row.server === 'A' || row.server === 'B'), '请核对重发的原发球方。')
    }
    check((start === null && end === null) ||
      (natural(start, MAX_TIME) && natural(end, MAX_TIME) && start < end),
      '起止时刻须同时填写或留空，结束须晚于开始。')
    check(line(note, 120), '备注请用单行文字，最多 120 字。')
    return row
  }

  function action(input) {
    check(input !== null && typeof input === 'object')
    const type = field(input, 'type')
    const names = ['type']
    switch (type) {
      case 'add':
      case 'insert': names.push('entry'); break
      case 'edit': names.push('id', 'entry'); break
      case 'begin': names.push('start'); break
      case 'limit':
      case 'finish': names.push('end'); break
      case 'split': names.push('id', 'start', 'cut', 'end'); break
      case 'move': names.push('id', 'delta'); break
      case 'config': names.push('config'); break
      case 'undo':
      case 'redo': break
      default: throw new Error('无法识别这项操作。')
    }
    const result = record(input, names)
    check(result.type === type)
    if (Object.hasOwn(result, 'entry')) result.entry = entry(result.entry)
    if (type === 'config') result.config = settings(result.config)
    if (type === 'move') check(result.delta === 1 || result.delta === -1, '只能每次移动一行。')
    if (type === 'begin') check(natural(result.start,MAX_TIME))
    if (type === 'finish' || type === 'limit') check(result.end === null || natural(result.end,MAX_TIME))
    if (type === 'split') {
      const {start, cut, end} = result
      check([start,cut,end].every(t => natural(t, MAX_TIME)) && cut-start >= 500 && end-cut >= 500,
        '请定位到两球之间，前后各留至少半秒。')
    }
    return result
  }

  function splitRows(rows, {id, start, cut, end}, seq) {
    check(seq + 2 <= MAX_OPS, '剩余修订次数不足以拆开后核对两球，本次未修改。')
    check(rows.length + (id === null ? 2 : 1) <= MAX_ROWS, '拆分后超过 256 条，本次未修改。')
    check(rows.every(row => row.start !== null), '请先补齐每球的起止时刻。')
    let index = rows.findIndex(row => row.start >= start)
    if (index < 0) index = rows.length
    const original = id === null ? null : rows[index]
    if (id !== null) {
      check(original && original.id === id && original.choice === 'pending' &&
        original.start === start && original.end === end, '这条待确认记录已变化，请重新核对。')
    }
    // Work on the private copy only. The overlap check below validates
    // both neighbours before the journal accepts this single operation.
    rows.splice(index, original ? 1 : 0,
      {id:original ? id : seq, choice:'pending', start, end:cut, note:original ? original.note : '手动拆分'},
      {id:original ? seq : SPLIT_OFFSET + seq, choice:'pending', start:cut, end, note:'手动拆分'})
  }

  function revise(state, command, seq) {
    const {config, rows, begin = 0, finish = null, limit = null} = state
    if (command.type === 'begin') {
      const start = command.start
      check(start >= (config.previousEnd ?? 0), '本局起点不能早于上一局结束时间。')
      check(start !== begin, '本局起点没有变化。')
      if (start) {
        check(seq < MAX_OPS, '剩余修订次数不足以撤销起点，本次未修改。')
        check(rows.every(r => r.start !== null && r.start >= start),
          '本局起点不能越过已有记录。请定位到第一球之前。')
      }
      check(limit === null || start < limit, '本局起点必须早于本局终点。')
      return {...state, begin:start}
    }
    // A user-selected recording boundary may precede any scored rally.
    // It never supplies a point or changes the legacy last-row rule.
    if (command.type === 'limit') {
      const end = command.end
      check(finish === null, '请先取消手动局末。')
      check(end !== limit, '本局终点没有变化。')
      if (end !== null) {
        check(seq < MAX_OPS, '剩余修订次数不足以撤销终点，本次未修改。')
        check(end > begin, '本局终点必须晚于本局起点。')
        check(rows.every(r => r.end !== null && r.end <= end),
          '本局终点不能截掉已有记录。请定位到最后一球之后。')
      }
      return {...state, limit:end}
    }
    if (command.type === 'finish') {
      check(limit === null, '请先取消本局终点。')
      // One reversible boundary, never a fabricated point. Derive the allowed
      // instant from the last saved interval, not from the next candidate.
      if (command.end === null) check(finish !== null, '尚未指定局末。')
      else {
        check(seq < MAX_OPS, '剩余修订次数不足以撤销局末，本次未修改。')
        check(finish === null && rows.at(-1)?.end === command.end &&
          rows.every(r=>r.start !== null) && rows.some(r=>r.choice==='A' || r.choice==='B'),
          '请核对本局最后一条记录。')
      }
      return {...state, finish:command.end}
    }
    if (command.type === 'config') {
      check(config.previousEnd === command.config.previousEnd, '不能更改上一局结束时间。')
      check(JSON.stringify(config) !== JSON.stringify(command.config), '设置没有变化。')
      return {...state, config:command.config}
    }
    const next = rows.slice()
    if (command.type === 'split') {
      splitRows(next, command, seq)
    } else if (command.type === 'add' || command.type === 'insert') {
      check(rows.length < MAX_ROWS, '最多保留 256 个回合，请先下载工作稿。')
      let index = rows.length
      if (command.type === 'insert') {
        const {start} = command.entry
        check(start !== null && rows.every(row => row.start !== null), '按时间补记前，请先补齐每球的起止时刻。')
        const later = rows.findIndex(row => row.start >= start)
        if (later >= 0) index = later
      }
      next.splice(index, 0, {id: seq, ...command.entry})
    } else {
      const i = rows.findIndex(row => row.id === command.id)
      check(i >= 0, '未找到要修改的回合。')
      if (command.type === 'edit') {
        const replacement = {id: command.id, ...command.entry}
        check(JSON.stringify(rows[i]) !== JSON.stringify(replacement), '回合记录没有变化。')
        next[i] = replacement
      } else {
        const j = i + command.delta
        check(j >= 0 && j < rows.length, '该回合不能再向这个方向移动。')
        next[i] = rows[j]
        next[j] = rows[i]
      }
    }
    let stop = 0
    for (const row of next) {
      check(!begin || (row.start !== null && row.start >= begin), '这条记录早于本局起点。请先调整本局起点。')
      check(finish === null || (row.end !== null && row.end <= finish), '超出手动局末，请先取消局末。')
      check(limit === null || (row.end !== null && row.end <= limit), '超出本局终点，请在「更多」中调整。')
      if (row.start === null) continue
      check(row.start >= stop, '时刻重叠或次序相反，请检查前后的回合。')
      stop = row.end
    }
    return {...state, rows:next}
  }

  // Undo restores a prior state, never a prior operation number. An abandoned
  // redo branch remains in the journal and is checked again on every replay.
  function step(history, command) {
    const {book, undo, redo, current} = history
    const parent = book.ops.length
    check(parent < MAX_OPS, '已达 1024 次修订上限，请下载并保留工作稿。')
    const seq = parent + 1
    if (command.type === 'undo') {
      check(undo.length, '没有可撤销的操作。')
      redo.push(current)
      history.current = undo.pop()
    } else if (command.type === 'redo') {
      check(redo.length, '没有可重做的操作。')
      undo.push(current)
      history.current = redo.pop()
    } else {
      history.current = revise(current, command, seq)
      undo.push(current)
      redo.length = 0
    }
    book.ops.push({seq, parent, action: command})
  }

  function replay(input) {
    const fields = ['schema','id','base','ops']
    if (input && Object.hasOwn(input,'scanRanges')) fields.push('scanRanges')
    const book = record(input, fields)
    if (fields.length === 5) {
      // Optional scan evidence, never a decision or a revision. Require a
      // chronological list of integer millisecond pairs with no overlap.
      let end = 0
      book.scanRanges = list(book.scanRanges, 180000).map(pair => {
        const [a,b] = list(pair,2)
        check(natural(a,MAX_TIME) && natural(b,MAX_TIME) && a >= end && b > a)
        end = b
        return [a,b]
      })
      check(book.scanRanges.length > 0)
    }
    check(book.schema === 1, '不支持此工作稿版本。')
    check(typeof book.id === 'string' && /^[0-9a-f]{32}$/.test(book.id), '工作稿编号无效。')
    book.base = settings(book.base)
    const journal = list(book.ops, MAX_OPS)
    book.ops = []
    // A preceding game is outside this journal. Even undoing all edits
    // must leave its time span out of scans, new rows and saved evidence.
    const begin = book.base.previousEnd ?? 0
    if (book.scanRanges) check(book.scanRanges[0][0] >= begin)
    const history = {book, current: {config: book.base, rows: [], begin}, undo: [], redo: []}
    for (const item of journal) {
      const raw = record(item, ['seq', 'parent', 'action'])
      check(raw.seq === book.ops.length + 1 && Object.is(raw.parent, book.ops.length),
        '修订记录不连续，请检查原文件。')
      step(history, action(raw.action))
    }
    return history
  }

  function hex(bytes) {
    return Array.from(bytes, b => b.toString(16).padStart(2, '0')).join('')
  }

  function create(config) {
    const base = settings(config)
    let id
    try {
      id = hex(globalThis.crypto.getRandomValues(new Uint8Array(16)))
    } catch {
      throw new Error('无法生成工作稿编号，请使用支持本机安全随机数的浏览器。')
    }
    return freeze({schema: 1, id, base, ops: []})
  }

  function apply(input, rev, change) {
    const history = replay(input)
    check(Object.is(rev, history.book.ops.length), '修订已变化，请重新核对。')
    step(history, action(change))
    return freeze(history.book)
  }

  function view({book, current, undo, redo}) {
    const {config} = current
    const {initial, target, game} = config
    const points = [0, 0]
    const threshold = target === 21 ? 11 : 8
    const canChange = game === 3 && target !== null && initial !== null &&
      Math.max(...initial) < threshold
    let score = initial
    let pending = 0, untimed = 0, after = 0
    let terminal = null, change = null
    const rows = current.rows.map(row => {
      const {choice, id} = row
      const scored = choice === 'A' || choice === 'B'
      if (choice === 'pending') pending++
      if (row.start === null) untimed++
      if (terminal !== null && (scored || choice === 'let')) after++
      if (scored) {
        points[choice === 'A' ? 0 : 1]++
        if (initial !== null) {
          score = [initial[0] + points[0], initial[1] + points[1]]
          if (terminal === null && finished(score, target)) terminal = id
          if (canChange && change === null && Math.max(...score) >= threshold) change = id
        }
      }
      return {...row, score}
    })
    return freeze({
      rev: book.ops.length, config, rows, score, points, pending, untimed, terminal, after,
      begin:current.begin ?? 0, finish:current.finish ?? null, limit:current.limit ?? null,
      change, canUndo: undo.length > 0, canRedo: redo.length > 0
    })
  }

  function project(input) {
    return view(replay(input))
  }

  function clock(ms) {
    if (ms === null) return ''
    check(natural(ms, MAX_TIME), '时刻须为小于 100 小时的非负整数毫秒。')
    const pad = (number, width = 2) => String(number).padStart(width, '0')
    return Math.floor(ms / 3600000) + ':' + pad(Math.floor(ms / 60000) % 60) +
      ':' + pad(Math.floor(ms / 1000) % 60) + '.' + pad(ms % 1000, 3)
  }

  async function checksum(book) {
    const bytes = new TextEncoder().encode(JSON.stringify(book))
    try {
      return hex(new Uint8Array(await globalThis.crypto.subtle.digest('SHA-256', bytes)))
    } catch {
      throw new Error('当前浏览器无法校验工作稿，请改用支持本机摘要计算的浏览器。')
    }
  }

  function sizeCheck(data) {
    check(typeof data === 'string' && data.length <= MAX_BYTES &&
      new TextEncoder().encode(data).length <= MAX_BYTES, '请选择不超过 2 MiB 的工作稿。')
  }

  async function pack(input) {
    // Rebuild before yielding so later changes to input cannot alter this copy.
    const {book} = replay(input)
    const output = JSON.stringify({book, sha256: await checksum(book)})
    sizeCheck(output)
    return output
  }

  async function unpack(data) {
    sizeCheck(data)
    let raw
    try {
      raw = JSON.parse(data)
    } catch {
      throw new Error('工作稿无法解析，请检查原文件。')
    }
    const envelope = record(raw, ['book', 'sha256'])
    const {sha256} = envelope
    check(typeof sha256 === 'string' && /^[0-9a-f]{64}$/.test(sha256), '工作稿缺少有效摘要。')
    const {book} = replay(envelope.book)
    // Canonical re-encoding also catches duplicate keys, narrowing of numbers,
    // ambiguous escapes and leading or trailing bytes.
    check(JSON.stringify({book, sha256}) === data, '工作稿编码与原格式不符。')
    check(await checksum(book) === sha256, '工作稿校验失败，请查找未改动的副本。')
    return freeze(book)
  }

  function text(input) {
    const history = replay(input)
    const v = view(history)
    const {title, mode, game, target, initial} = v.config
    const pair = score => score === null ? '未知' : score.join('∶')
    const lines = [
      '羽迹 · 单局逐分表（手录）',
      '场次简称　' + title,
      '工作稿　' + history.book.id + '　修订 ' + v.rev,
      '局次　' + (game === null ? '未知' : '第 ' + game + ' 局') + '　' + modes[mode],
      '预设　' + (target === null ? '未知' : target + ' 分制，' + (target === 21 ? 30 : 21) + ' 封顶'),
      '甲∶乙　起分 ' + pair(initial) + '　本稿新增 ' + pair(v.points) + '　暂记比分 ' + pair(v.score),
      '共 ' + v.rows.length + ' 回合　待核 ' + v.pending + ' 条　缺手录时刻 ' + v.untimed + ' 条'
    ]
    if (initial === null) lines.push('起分未知，仅统计本稿新增得分。')
    else if (Math.max(...initial) > 0) lines.push('从局中起记，起分之前的回合未录入。')
    if (target === null || initial === null) lines.push('预设或起分未知，无法判断局末。')
    else if (v.terminal === null) lines.push('按已记得分尚未达到预设局末。')
    else lines.push('按已记得分，回合 #' + v.terminal + ' 首次达到预设局末。')
    if (v.change !== null) lines.push('决胜局换边提示　回合 #' + v.change + ' 后，甲乙身份保持不变。')
    if (v.limit !== null) lines.push('本局终点　' + clock(v.limit))
    if (v.finish !== null) lines.push('手动局末　' + clock(v.finish))
    if (v.after) lines.push('局末后仍有 ' + v.after + ' 条得分或重发记录，请核对。')
    if (v.pending) lines.push('仍有待核回合，暂未计分。')
    lines.push('重发由原发球员重发。重播和训练不计分。', '手录时刻仅供查找，未核验录像或整场成绩。', '')
    for (const [index, row] of v.rows.entries()) {
      const when = row.start === null ? '时刻未记' : clock(row.start) + ' – ' + clock(row.end)
      const server = row.choice !== 'let' ? '' : '　' +
        (row.server === 'A' ? '甲方发球员重发' : row.server === 'B' ? '乙方发球员重发' : '原发球方待核')
      lines.push('第 ' + (index + 1) + ' 条　回合 #' + row.id + '　' + when +
        '　' + choices[row.choice] + server + '　甲∶乙 ' + pair(row.score) + (row.note ? '　备注 ' + row.note : ''))
    }
    return lines.join('\r\n') + '\r\n'
  }

  globalThis.RallyBook = Object.freeze({create, apply, project, pack, unpack, text, clock, maxOps:MAX_OPS})
})()

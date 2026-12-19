'use strict'

;(() => {
  const byId = id => document.getElementById(id)
  const skills = JSON.parse(byId('skills').textContent)
  const catalog = new Map(skills.map(skill => [skill.id, skill]))
  const categories = ['全部', ...new Set(skills.map(skill => skill.cat))]
  const sections = [
    ['look', '观察点', 'eye'], ['risk', '易混淆', 'compare'],
    ['drill', '练习', 'target'], ['metric', '复测', 'repeat'],
    ['view', '建议机位', 'camera'], ['need', '取证条件', 'checklist'],
  ]
  const notes = {
    T53: '术语待确认',
    T73: '只复看已有录像。替代练习只做站立防守，不扑地。',
  }
  const saved = new Set()
  const search = byId('search')
  const tier = byId('tier')
  const picker = byId('picker')
  const results = byId('results')
  const dialog = byId('savedDialog')
  let category = '后场技术'
  let active = null
  let timer

  function element(name, text) {
    const node = document.createElement(name)
    if (text !== undefined) node.textContent = text
    return node
  }

  function glyph(name) {
    const ns = 'http://www.w3.org/2000/svg'
    const svg = document.createElementNS(ns, 'svg')
    const use = document.createElementNS(ns, 'use')
    svg.setAttribute('class', 'icon')
    svg.setAttribute('aria-hidden', 'true')
    use.setAttribute('href', '#' + name)
    svg.append(use)
    return svg
  }

  function announce(text) {
    const box = byId(dialog.open ? 'savedMessage' : 'message')
    clearTimeout(timer)
    byId('message').textContent = ''
    byId('savedMessage').textContent = ''
    box.textContent = text
    if (!dialog.open) box.scrollIntoView({block: 'nearest'})
    timer = setTimeout(() => { box.textContent = '' }, 2400)
  }

  function fields(item) {
    return [['动作口令', item.cue], ...sections.map(([key, label]) => [label, item[key]])]
  }

  function groupName(item) {
    return item.cat === item.group ? item.cat : item.cat + ' · ' + item.group
  }

  function description(item) {
    return groupName(item) + ' · 识别规划 ' + item.tier + '（仅供查阅）'
  }

  function directory() {
    const pages = byId('printDirectory')
    pages.append(element('h1', '羽迹 · 羽毛球技术库　' + skills.length + ' 项'))
    for (const item of skills) {
      const page = element('article')
      page.dataset.id = item.id
      page.append(element('h2', item.id + ' · ' + item.name), element('p', description(item)))
      if (notes[item.id]) page.append(element('strong', notes[item.id]))
      for (const [label, value] of fields(item)) {
        const line = element('p')
        line.append(element('strong', label), value)
        page.append(line)
      }
      pages.append(page)
    }
  }

  function download(ids, filename) {
    if (!ids.length) return
    const blocks = ids.map(id => {
      const item = catalog.get(id)
      const lines = [item.id + ' · ' + item.name, description(item)]
      if (notes[id]) lines.push(notes[id])
      for (const [label, value] of fields(item)) lines.push(label + '　' + value)
      return lines.join('\r\n')
    })
    const file = new Blob(['\ufeff', blocks.join('\r\n\r\n'), '\r\n'], {type: 'text/plain;charset=utf-8'})
    const link = element('a')
    link.download = filename
    try {
      link.href = URL.createObjectURL(file)
      document.body.append(link)
      link.click()
      announce('已请求导出 ' + ids.length + ' 项，请查看浏览器下载记录。')
    } catch {
      announce('未能导出，请检查浏览器的下载设置。')
    } finally {
      link.remove()
      if (link.href) setTimeout(() => URL.revokeObjectURL(link.href), 30000)
    }
  }

  function savedState() {
    byId('savedCount').textContent = saved.size
    const selected = saved.has(active)
    const button = byId('save')
    button.setAttribute('aria-pressed', selected)
    button.querySelector('span').textContent = selected ? '已收藏' : '收藏本项'
    byId('clearSaved').disabled = byId('exportSaved').disabled = !saved.size
  }

  function choose(id, focus = false) {
    byId('message').textContent = ''
    active = id
    const item = catalog.get(id)
    const article = byId('detail')
    article.hidden = !item
    byId('empty').hidden = Boolean(item)
    byId('exportCurrent').disabled = byId('save').disabled = !item
    savedState()
    for (const button of results.querySelectorAll('button')) {
      if (button.dataset.id === id) button.setAttribute('aria-current', 'true')
      else button.removeAttribute('aria-current')
    }
    for (const key of ['code', 'title', 'category', 'group', 'cue', 'grade', 'fields', 'caution']) {
      byId(key).replaceChildren()
    }
    if (!item) {
      delete article.dataset.id
      delete byId('grade').dataset.tier
      return
    }
    picker.value = id
    article.dataset.id = id
    byId('code').textContent = id
    byId('title').textContent = item.name
    byId('category').textContent = item.cat
    byId('group').textContent = item.cat === item.group ? '' : item.group
    byId('group').previousElementSibling.hidden = item.cat === item.group
    byId('cue').textContent = item.cue
    byId('grade').textContent = byId('grade').dataset.tier = item.tier
    byId('caution').hidden = !notes[id]
    byId('caution').textContent = notes[id] || ''
    for (const [key, label, symbol] of sections) {
      const section = element('section')
      const heading = element('h3')
      heading.append(glyph(symbol), label)
      section.append(heading, element('p', item[key]))
      byId('fields').append(section)
    }
    if (focus) {
      byId('title').focus()
      byId('title').scrollIntoView({block: 'nearest'})
    }
  }

  function filter(preferred = active, focus = false) {
    const terms = search.value.trim().toLowerCase().split(/\s+/).filter(Boolean)
    const matches = skills.filter(item => {
      if (category !== '全部' && item.cat !== category) return false
      if (tier.value !== '全部' && item.tier !== tier.value) return false
      const values = Object.values(item).map(text => text.toLowerCase())
      return terms.every(term => values.some(text => text.includes(term)))
    })
    for (const button of byId('categories').children) {
      button.setAttribute('aria-pressed', button.dataset.cat === category)
    }
    byId('matches').textContent = matches.length + ' 项匹配'
    results.replaceChildren()
    picker.replaceChildren()
    picker.disabled = !matches.length
    if (!matches.length) picker.add(new Option('暂无匹配', ''))
    let previous
    for (const item of matches) {
      const group = category === '全部' ? groupName(item) : item.group
      if (group !== previous) results.append(element('h3', group))
      previous = group
      const button = element('button')
      button.dataset.id = item.id
      button.append(element('span', item.id), item.name)
      button.addEventListener('click', () => {
        choose(item.id)
        if (byId('detail').getBoundingClientRect().top < 0) {
          byId('detail').scrollIntoView({block: 'start'})
        }
      })
      results.append(button)
      picker.add(new Option(item.id + ' · ' + item.name, item.id))
    }
    choose(matches.some(x => x.id === preferred) ? preferred : (matches[0]?.id || null), focus)
    results.scrollTop = 0
    revealRow()
  }

  function revealRow() {
    if (!results.clientHeight) return
    const button = results.contains(document.activeElement)
      ? document.activeElement : results.querySelector('[aria-current]')
    if (!button) return
    const row = button.getBoundingClientRect()
    const pane = results.getBoundingClientRect()
    if (row.top < pane.top) results.scrollTop += row.top - pane.top - 8
    else if (row.bottom > pane.bottom) results.scrollTop += row.bottom - pane.bottom + 8
  }

  function resetTo(id) {
    category = catalog.get(id).cat
    tier.value = '全部'
    search.value = ''
    filter(id, true)
  }

  function confirming(on) {
    byId('savedMessage').textContent = ''
    byId('savedActions').hidden = on
    byId('confirmation').hidden = !on
    byId('savedList').inert = on
    if (on) {
      byId('confirmNote').textContent = '清空这 ' + saved.size + ' 项收藏？已导出的文本会保留。'
      byId('cancelClear').focus()
    }
  }

  function listSaved() {
    savedState()
    const list = byId('savedList')
    byId('emptyList').hidden = saved.size > 0
    list.replaceChildren()
    for (const id of saved) {
      const item = catalog.get(id)
      const line = element('li')
      line.dataset.id = id
      const jump = element('button')
      jump.dataset.jump = id
      jump.className = 'flat'
      jump.append(element('span', id), item.name)
      jump.addEventListener('click', () => {
        dialog.close()
        resetTo(id)
      })
      const remove = element('button')
      remove.dataset.remove = id
      remove.className = 'flat'
      remove.setAttribute('aria-label', '移除' + item.name)
      remove.append(glyph('cross'))
      remove.addEventListener('click', () => {
        const index = [...saved].indexOf(id)
        saved.delete(id)
        listSaved()
        const next = list.children[index] || list.lastElementChild
        const focus = next ? next.querySelector('[data-remove]') : byId('closeSaved')
        announce('已移除' + item.name)
        focus.focus()
        focus.scrollIntoView({block: 'nearest'})
      })
      line.append(jump, remove)
      list.append(line)
    }
  }

  for (const cat of categories) {
    const button = element('button', cat)
    button.dataset.cat = cat
    const count = cat === '全部' ? skills.length : skills.filter(item => item.cat === cat).length
    button.append(element('span', count))
    button.addEventListener('click', () => {
      category = cat
      search.value = ''
      filter()
    })
    byId('categories').append(button)
  }
  search.addEventListener('input', () => {
    category = '全部'
    filter()
  })
  tier.addEventListener('change', () => filter())
  picker.addEventListener('change', () => choose(picker.value, true))
  byId('reset').addEventListener('click', () => resetTo('T01'))
  byId('save').addEventListener('click', () => {
    if (!active) return
    if (saved.has(active)) {
      saved.delete(active)
      announce('已从收藏移除')
    } else {
      saved.add(active)
      announce('已加入收藏。刷新或关闭前请先导出。')
    }
    savedState()
  })
  byId('exportCurrent').addEventListener('click', () => {
    if (active) download([active], '羽迹-' + active + '.txt')
  })
  byId('openSaved').addEventListener('click', () => {
    confirming(false)
    listSaved()
    dialog.showModal()
    byId('savedList').scrollTop = 0
  })
  byId('closeSaved').addEventListener('click', () => dialog.close())
  byId('exportSaved').addEventListener('click', () => download([...saved], '羽迹-教学收藏.txt'))
  byId('clearSaved').addEventListener('click', () => confirming(true))
  byId('cancelClear').addEventListener('click', () => {
    confirming(false)
    byId('clearSaved').focus()
  })
  byId('confirmClear').addEventListener('click', () => {
    saved.clear()
    confirming(false)
    listSaved()
    byId('closeSaved').focus()
    announce('已清空收藏')
  })
  dialog.addEventListener('cancel', event => {
    if (!byId('confirmation').hidden) {
      event.preventDefault()
      byId('cancelClear').click()
    }
  })
  byId('printAll').addEventListener('click', () => window.print())

  // A layout change may hide the focused element before resize is delivered.
  // Keep only a focus that belonged to the directory when it disappeared.
  let directoryFocus = null
  document.addEventListener('focusin', ({target}) => {
    directoryFocus = target === picker || results.contains(target) ? target : null
  })
  document.addEventListener('focusout', ({target}) => {
    if (target === directoryFocus && target.getClientRects().length) directoryFocus = null
  })
  window.addEventListener('resize', () => {
    const row = results.querySelector('[aria-current]')
    if (!row || dialog.open) return
    const wide = Boolean(results.clientHeight)
    if (directoryFocus && directoryFocus.isConnected && !directoryFocus.getClientRects().length &&
        (document.activeElement === document.body || document.activeElement === directoryFocus)) {
      const replacement = wide ? row : picker
      replacement.focus({preventScroll: true})
    }
    revealRow()
    const focused = document.activeElement
    if (focused === picker || results.contains(focused)) {
      focused.scrollIntoView({block: 'nearest'})
    } else if (focused === byId('title')) {
      focused.scrollIntoView({block: 'nearest'})
      if (wide) row.scrollIntoView({block: 'nearest'})
    }
  })

  // Do not revive a previous selection from the browser's back/forward cache.
  window.addEventListener('pageshow', event => {
    if (event.persisted) {
      saved.clear()
      dialog.close()
      listSaved()
      category = '后场技术'
      search.value = ''
      tier.value = '全部'
      filter('T01')
    }
  })
  search.value = ''
  tier.value = '全部'
  directory()
  filter('T01')
})()

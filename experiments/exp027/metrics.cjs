// TEST-289. Intervals use integer milliseconds and exclude their right endpoint.
'use strict'

function summarize(rows, from, endMs, commonStart) {
  if (!Array.isArray(rows)) throw new TypeError('Expected an array of intervals')
  const stats = {count:0, walk:0, repeat:0, over30:0, longestMs:0, coveredMs:0}
  const spans = []
  let commonMs = 0
  let cursor = from
  for (const row of rows) {
    if (!row || typeof row !== 'object' || Array.isArray(row) ||
        Object.keys(row).length !== 4 || !['start','end','walk','repeat'].every(k => Object.hasOwn(row,k))) {
      throw new TypeError('Invalid interval fields')
    }
    const {start, end, walk, repeat} = row
    if (typeof walk !== 'boolean' || typeof repeat !== 'boolean' || (walk && repeat)) {
      throw new TypeError('Invalid interval flags')
    }
    if (!Number.isSafeInteger(start) || !Number.isSafeInteger(end) ||
        start < cursor || end <= start || end > endMs) {
      throw new RangeError('Invalid interval bounds or order')
    }
    cursor = end
    if (walk) {
      stats.walk++
      continue
    }
    const duration = end - start
    stats.count++
    if (repeat) stats.repeat++
    if (duration > 30000) stats.over30++
    stats.longestMs = Math.max(stats.longestMs, duration)
    stats.coveredMs += duration

    // Only the comparison is clipped. Keep the original run's totals above.
    const left = Math.max(start, commonStart)
    if (left < end) {
      spans.push({start:left, end})
      commonMs += end - left
    }
  }
  return {stats, spans, commonMs}
}

function intersect(a, b) {
  let i = 0, j = 0, ms = 0
  while (i < a.length && j < b.length) {
    const x = a[i], y = b[j]
    ms += Math.max(0, Math.min(x.end, y.end) - Math.max(x.start, y.start))
    if (x.end <= y.end) i++
    if (y.end <= x.end) j++
  }
  return ms
}

function measure(a, b, endMs, startMs = 250) {
  if (!Number.isSafeInteger(endMs) || !Number.isSafeInteger(startMs) || startMs < 0 || endMs <= startMs) {
    throw new RangeError('Invalid comparison window')
  }
  const left = summarize(a, 0, endMs, startMs)
  const right = summarize(b, startMs, endMs, startMs)
  const intersectionMs = intersect(left.spans, right.spans)
  const aOnlyMs = left.commonMs - intersectionMs
  const bOnlyMs = right.commonMs - intersectionMs
  const symmetricDiffMs = aOnlyMs + bOnlyMs
  const unionMs = intersectionMs + symmetricDiffMs
  const common = {startMs, endMs, intersectionMs, unionMs, aOnlyMs, bOnlyMs, symmetricDiffMs,
    iou:unionMs ? intersectionMs / unionMs : null}
  return {a:left.stats, b:right.stats, common}
}

module.exports = {measure}

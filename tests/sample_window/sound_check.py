"""Validate independent audio observations from the isolated WebView2 test."""
import base64
from fractions import Fraction
import math

import markers


def _require(ok, why):
    if not ok:
        raise ValueError(why)


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _exact(value):
    # Compare the recorded decimal milliseconds/seconds and sample fractions
    # without a binary rounding error or a tolerance near the cutoff.
    return Fraction(str(value))


def _clock(rows, size, rate, frames):
    _require(type(rows) is list and len(rows) > 1 and type(rate) is int and rate in (44100,48000),
             "missing observations")
    for i, row in enumerate(rows):
        _require(type(row) is list and len(row) == size and all(_number(v) and v >= 0 for v in row[:5]),
                 "invalid clock sample")
        _require(all(type(row[j]) is int for j in (0, 3, 4)) and row[3] == rate and row[4] == frames,
                 "format changed")
        if i:
            prev = rows[i-1]
            _require(row[0] == prev[0]+1 and row[1] >= prev[1] and row[2] >= prev[2], "discontinuous clock")
            limit = Fraction(1000*frames, rate)+45
            _require(_exact(row[1])-_exact(prev[1]) < limit and
                     1000*(_exact(row[2])-_exact(prev[2])) < limit, "clock jump")
            if size == 7:
                _require(row[1] > prev[1] and row[2] > prev[2], "monitor stalled")
            elapsed = _exact(row[1])-_exact(rows[0][1])
            _require(abs(elapsed-Fraction(1000*i*frames, rate)) < 65, "local clock drift")
            # After startup, callbacks may arrive in pairs. Compare across
            # several blocks so a single batch need not span wall time.
            if i >= 8:
                _require(row[2] > rows[i-8][2], "frozen media time")
    duration = Fraction(1000*(len(rows)-1)*frames, rate)
    _require(abs(_exact(rows[-1][1])-_exact(rows[0][1])-duration) <= 150 and
             abs(1000*(_exact(rows[-1][2])-_exact(rows[0][2]))-duration) <= 150, "clock stalled")


def samples(rows, rate):
    """Read contiguous AudioData blocks. Check each plane before concatenation."""
    _require(type(rows) is list and rows and type(rows[0]) is list and len(rows[0]) == 8, "empty track")
    frames = rows[0][4]
    _require(type(frames) is int and 128 <= frames <= 4096, "unexpected block size")
    _clock(rows, 8, rate, frames)
    _require(len(rows)*frames >= rate//4, "short track")
    result = bytearray()
    for row in rows:
        _require(type(row[5]) is int and row[5] == 2 and row[6] == "f32-planar" and type(row[7]) is str,
                 "unexpected stereo format")
        pcm = base64.b64decode(row[7], validate=True)
        _require(len(pcm) == 4*frames, "incomplete frame")
        result.extend(pcm)
    return bytes(result)


def playback(rows, reference, rate, expected, *, valid=None):
    actual = samples(rows, rate)
    if valid is not None:
        _require(valid*4 <= len(actual) and not any(actual[valid*4:]), "audio beyond declared end")
        actual = actual[:valid*4]
    result = markers.match(reference, actual, rate, expected)
    _require(markers.passed(result), "marker mismatch " + repr(result["errors"]))
    return result


def levels(rows, rate, quiet):
    """An empty / suspended renderer is never counted as silence."""
    _clock(rows, 7, rate, 2048)
    ms = Fraction(1000*len(rows)*2048, rate)
    _require(ms >= 500 and 1000*(_exact(rows[-1][2])-_exact(rows[0][2])) >= 500 and
             _exact(rows[-1][1])-_exact(rows[0][1]) >= 500,
             "monitor interval too short")
    for row in rows:
        for peak in row[5:]:
            _require(_number(peak) and (peak == 0 if quiet else .02 < peak < .8), "monitor level")
    return dict(ms=round(float(ms), 2), count=len(rows), maximum=max(max(r[5:]) for r in rows))


def _batch_start(rows, i):
    if i == 0 or _exact(rows[i][1])-_exact(rows[i-1][1]) > 1:
        return i
    _require(rows[i][1] >= rows[i-1][1] and 0 <= 1000*(_exact(rows[i][2])-_exact(rows[i-1][2])) <= 1,
             "batch clock mismatch")
    _require(i == 1 or _exact(rows[i-1][1])-_exact(rows[i-2][1]) > 1, "unexpected batch size")
    return i-1


def track_clock(rows, start):
    """After format and waveform checks, compare every block to the same origin."""
    base = _exact(rows[0][1])
    period = Fraction(1000*rows[0][4], rows[0][3])
    pairs = above = 0
    arrival = clock = batch = peak = 0
    for i, row in enumerate(rows):
        elapsed = _exact(row[1])-base
        position = (_exact(row[2])-start)*1000
        first = _batch_start(rows, i)
        pairs += int(first != i)
        raw = i*period-position
        above += int(abs(raw) > 70)
        peak = max(peak, abs(raw))
        arrival = max(arrival, abs(i*period-elapsed))
        clock = max(clock, abs(elapsed-position))
        batch = max(batch, abs(first*period-position))
        _require(-45 < raw < 100 and arrival < 65 and clock <= 70 and batch <= 70, "track timing")
    return dict(pairs=pairs, above70=above, rawPeakMs=round(float(peak), 3),
                arrivalMs=round(float(arrival), 3), clockMs=round(float(clock), 3), batchMs=round(float(batch), 3))


def frame_link(rows, stamp, start, lo, hi):
    """Bracket both sides of a screenshot on the same performance clock.

    The track may be prefetched. Measure the latest block already delivered
    when each edge was sampled, independently of the media time in the row.
    """
    from bisect import bisect_right
    _require(len(stamp) == 4 and all(_number(x) for x in stamp), "screenshot clocks")
    a, t, b, u = map(_exact, stamp)
    lo, hi = _exact(lo), _exact(hi)
    _require(0 <= a < b and lo <= t < u < hi and abs(b-a-1000*(u-t)) <= 40, "screenshot motion")
    times = [_exact(x[1]) for x in rows]
    offsets = dict(prefetchMs=[], batchMs=[], clockMs=[])
    for tick, pos in ((a, t), (b, u)):
        i = bisect_right(times, tick)-1
        _require(0 <= i < len(rows)-1 and times[i+1]-times[i] <= 65, "picture outside track")
        # Both adjacent media-clock observations must be consistent with
        # the displayed clock. They can share a timestamp on a batched read.
        _require(_exact(rows[i][2])-Fraction(1,40) <= pos <= _exact(rows[i+1][2])+Fraction(1,40),
                 "picture clock mismatch")
        first = _batch_start(rows, i)
        period = Fraction(rows[i][4], rows[i][3])
        audio = start + i*period
        batch = start + first*period
        clock = tick-times[0]-(pos-start)*1000
        _require(lo <= batch <= audio < hi, "picture not on the measured audio interval")
        _require(abs(clock) <= 70 and abs((batch-pos)*1000) <= 70, "picture timing")
        offsets["prefetchMs"].append(round(float((audio-pos)*1000), 3))
        offsets["batchMs"].append(round(float((batch-pos)*1000), 3))
        offsets["clockMs"].append(round(float(clock), 3))
    return offsets


def monitor_phases(records, rate):
    quiet = {"initial", "paused", "held", "tail", "stopped"}
    sequence = ["initial", "playing", "paused", "held", "resume"]
    if rate == 44100:
        sequence.append("tail")
    sequence.append("stopped")
    checked = {}
    last = None
    for phase in sequence:
        rows = records[phase]
        checked[phase] = levels(rows, rate, phase in quiet)
        _require(len(rows) == 16, "monitor block count")
        if last is not None:
            _require(all(rows[0][k] > last[k] for k in (0,1,2)), "reused monitor interval")
            elapsed = Fraction(1000*(rows[0][0]-last[0])*2048, rate)
            _require(abs(1000*(_exact(rows[0][2])-_exact(last[2]))-elapsed) < 45 and
                     abs(_exact(rows[0][1])-_exact(last[1])-elapsed) < 80, "inconsistent monitor interval")
        last = rows[-1]
    return checked

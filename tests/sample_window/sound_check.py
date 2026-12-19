"""Validate independent audio observations from the isolated WebView2 test."""
import base64
import math

import markers


def _require(ok, why):
    if not ok:
        raise ValueError(why)


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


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
            period = frames/rate
            _require(row[1]-prev[1] < period*1000+45 and row[2]-prev[2] < period+.045, "clock jump")
            if size == 7:
                _require(row[1] > prev[1] and row[2] > prev[2], "monitor stalled")
            _require(abs((row[1]-rows[0][1])/1000-i*period) < .065, "local clock drift")
            # After startup, callbacks may arrive in pairs. Compare across
            # several blocks so a single batch need not span wall time.
            if i >= 8:
                _require(row[2] > rows[i-8][2], "frozen media time")
    duration = (len(rows)-1)*frames/rate
    _require(abs((rows[-1][1]-rows[0][1])/1000-duration) <= .15 and
             abs(rows[-1][2]-rows[0][2]-duration) <= .15, "clock stalled")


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
    ms = 1000*len(rows)*2048/rate
    _require(ms >= 500 and rows[-1][2]-rows[0][2] >= .5 and rows[-1][1]-rows[0][1] >= 500,
             "monitor interval too short")
    for row in rows:
        for peak in row[5:]:
            _require(_number(peak) and (peak == 0 if quiet else .02 < peak < .8), "monitor level")
    return dict(ms=round(ms, 2), count=len(rows), maximum=max(max(r[5:]) for r in rows))

def frame_link(rows, stamp, start, lo, hi):
    """Bracket both sides of a screenshot on the same performance clock.

    The track may be prefetched. Measure the latest block already delivered
    when each edge was sampled, independently of the media time in the row.
    """
    from bisect import bisect_right
    _require(len(stamp) == 4 and all(_number(x) for x in stamp), "screenshot clocks")
    a, t, b, u = stamp
    _require(0 <= a < b and lo <= t < u < hi and abs(b-a-1000*(u-t)) <= 40, "screenshot motion")
    times = [x[1] for x in rows]
    offsets = []
    for tick, pos in ((a, t), (b, u)):
        i = bisect_right(times, tick)-1
        _require(0 <= i < len(rows)-1 and times[i+1]-times[i] <= 65, "picture outside track")
        # Both adjacent media-clock observations must be consistent with
        # the displayed clock. They can share a timestamp on a batched read.
        _require(rows[i][2]-.025 <= pos <= rows[i+1][2]+.025, "picture clock mismatch")
        audio = start + i*rows[i][4]/rows[i][3]
        delta = (audio-pos)*1000
        _require(abs(delta) <= 70 and lo <= audio < hi, "picture not on the measured audio interval")
        offsets.append(round(delta, 3))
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
            elapsed = (rows[0][0]-last[0])*2048/rate
            _require(abs(rows[0][2]-last[2]-elapsed) < .045 and
                     abs((rows[0][1]-last[1])/1000-elapsed) < .08, "inconsistent monitor interval")
        last = rows[-1]
    return checked

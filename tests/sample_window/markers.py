"""Deterministic stereo markers and PCM diagnostics for isolated playback tests.

All byte strings are interleaved left/right s16le. Positions and lengths count
stereo frames. Convert both streams to the same rate before calling match().
This module never opens a file, device or audio context.
"""
import math

import numpy as np


def _rate(rate):
    if type(rate) is not int or rate not in (44100, 48000):
        raise ValueError("expected 44100 or 48000 Hz")


def signal(rate, seconds):
    """Generate independent, non-repeating channels with a stable prefix."""
    _rate(rate)
    if type(seconds) not in (float, int) or not math.isfinite(seconds) or seconds <= 0:
        raise ValueError("expected a positive duration")
    frames = round(rate * seconds)
    if frames == 0:
        raise ValueError("duration shorter than one sample frame")

    # A tapered bandpass suppresses energy near DC and the high frequencies
    # most affected by AAC. Integer taps avoid per-clip floating-point scaling.
    n = np.arange(-64, 65)

    def lowpass(hz):
        w = 2 * hz / rate
        return w * np.sinc(w * n)

    taps = np.rint(32768 * np.hanning(len(n)) * (lowpass(5150) - lowpass(730))).astype(np.int32)
    pcm = np.empty((frames, 2), dtype="<i2")
    for lane in (0, 1):
        bits = np.random.PCG64(77 + lane).random_raw(frames + len(n) - 1)
        signs = (bits >> 63).astype(np.int32) * 2 - 1
        pcm[:, lane] = np.convolve(signs, taps, "valid") // 8
    return pcm.tobytes()


def _pcm(data):
    if not isinstance(data, bytes) or len(data) % 4:
        raise ValueError("expected two complete interleaved s16le channels")
    return np.frombuffer(data, dtype="<i2").reshape(-1, 2).astype(np.float64)


def _sums(x, width):
    running = np.concatenate(([0.0], np.cumsum(x)))
    return running[width:] - running[:-width]


def _score(dot, energy):
    # Inputs are integer PCM values represented exactly as float64. One unit
    # in the denominator keeps a completely silent block at zero correlation.
    return np.clip(dot / np.sqrt(np.maximum(energy, 1.0)), -1.0, 1.0)


def _correlations(ref, probe):
    """Signed cosine for every full alignment of probe inside ref."""
    size = 1 << (len(ref) + len(probe) - 2).bit_length()
    spectrum = np.fft.rfft(ref, size) * np.fft.rfft(probe[::-1], size)
    dots = np.fft.irfft(spectrum, size)[len(probe)-1:len(ref)]
    return _score(dots, _sums(ref * ref, len(probe)) * np.sum(probe * probe))


def _locate(ref, probe, first, last):
    values = _correlations(ref[first:last+len(probe)], probe)
    offset = int(np.argmax(np.abs(values)))
    # Preserve polarity. Choosing the largest positive peak alone could hide
    # an inverted channel under one of its sidelobes.
    return first + offset, float(values[offset])


def _channel(reference, x, lane, rate, expected, first, last):
    ref = reference[:, lane]
    source, score = _locate(ref, x, first, last)
    _, wrong = _locate(reference[:, 1-lane], x, first, last)
    controls = []
    shift = rate * 150 // 1000
    for start in (source - shift, source + shift):
        if 0 <= start <= len(ref) - len(x):
            alt = ref[start:start+len(x)]
            controls.append(float(abs(_score(np.sum(x * alt), np.sum(x * x) * np.sum(alt * alt)))))

    # Keep the time origin from the whole window when evaluating short gaps.
    # A 128-frame discontinuity can be invisible in a 16k-frame average.
    y = ref[source:source+len(x)]
    local = _score(_sums(x * y, 128), _sums(x * x, 128) * _sums(y * y, 128))
    worst = int(np.argmin(local))
    blocks = []
    for i in range(4):
        start, stop = i * len(x) // 4, (i + 1) * len(x) // 4
        pos, strength = _locate(ref, x[start:stop], first + start, last + start)
        # Express each quarter's estimate relative to the same first frame.
        blocks.append(dict(offset=start, source=pos-start, match=strength))
    return dict(source=source, match=score, peak=float(np.max(np.abs(x)) / 32768),
                swapped=abs(wrong), shifted=max(controls, default=None),
                deltaMs=(source-expected) * 1000 / rate, blocks=blocks,
                weakest=float(local[worst]), weakestAt=worst)


def _errors(metrics):
    left, right = metrics["channels"]
    if abs(left["source"] - right["source"]) > 4:
        yield "channel-skew"
    for name, channel in (("left", left), ("right", right)):
        pos = channel["source"]
        if not .08 < channel["peak"] < .6:
            yield name + "-level"
        if not .90 < channel["match"] <= 1:
            yield name + "-correlation"
        if not 0 <= channel["swapped"] < .20:
            yield name + "-swapped"
        if channel["shifted"] is None or not 0 <= channel["shifted"] < .20:
            yield name + "-shift-control"
        delta = (pos - metrics["expected"]) * 1000 / metrics["rate"]
        if channel["deltaMs"] != delta or abs(delta) > 70:
            yield name + "-time"
        if not .90 < channel["weakest"] <= 1:
            yield name + "-discontinuity"
        blocks = channel["blocks"]
        if len(blocks) != 4 or any(not .90 < b["match"] <= 1 or abs(b["source"] - pos) > 4
                                    for b in blocks):
            yield name + "-blocks"


def match(reference, actual, rate, expected):
    """Report a ±250 ms search including both channels and negative controls.

    expected is the estimated index in reference of the first actual sample
    frame. Reserve at least 150 ms of reference before or after the crop so a
    wrong-time control is possible. A missing control cannot pass.
    """
    _rate(rate)
    ref, data = _pcm(reference), _pcm(actual)
    if type(expected) is not int or expected < 0 or len(data) < rate // 4:
        raise ValueError("expected a non-negative frame index and at least 250 ms")
    first = max(0, expected - rate // 4)
    last = min(len(ref) - len(data), expected + rate // 4)
    if first > last:
        raise ValueError("no complete alignment in the search interval")
    channels = [_channel(ref, data[:, lane], lane, rate, expected, first, last) for lane in (0, 1)]
    metrics = dict(rate=rate, expected=expected, frames=len(data), channels=channels)
    metrics["errors"] = list(_errors(metrics))
    return metrics


def passed(metrics):
    """Recheck a diagnostic record, including one read back from JSON."""
    def number(value):
        return type(value) in (float, int) and math.isfinite(value)

    try:
        rate, frames = metrics["rate"], metrics["frames"]
        _rate(rate)
        if (type(frames) is not int or frames < rate // 4 or metrics["errors"] != []
                or type(metrics["expected"]) is not int or metrics["expected"] < 0):
            return False
        channels = metrics["channels"]
        if type(channels) is not list or len(channels) != 2:
            return False
        for c in channels:
            if (type(c["source"]) is not int or c["source"] < 0
                    or type(c["weakestAt"]) is not int or not 0 <= c["weakestAt"] <= frames - 128
                    or not all(number(c[k]) for k in ("match", "swapped", "shifted", "peak", "deltaMs", "weakest"))
                    or type(c["blocks"]) is not list):
                return False
            for i, block in enumerate(c["blocks"]):
                if (type(block["offset"]) is not int or block["offset"] != i * frames // 4
                        or type(block["source"]) is not int or block["source"] < 0
                        or not number(block["match"])):
                    return False
        return not any(_errors(metrics))
    except (KeyError, TypeError, ValueError, OverflowError):
        return False

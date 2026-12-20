"""Versioned human camera checks. No paths, media handles or floating point time."""
from collections import defaultdict
from copy import deepcopy
import hashlib
import json
import re


_FIELDS = ("court", "feet", "far", "shake")
_CLIP = ("stream", "startTicks", "stopTicks", "firstPts", "frames")
_ANSWERS = ("unknown", "good", "adjust")
_HEX = re.compile("[0-9a-f]{64}")
_ID = re.compile("[0-9a-f]{32}")
_DECIMAL = re.compile("0|-?[1-9][0-9]{0,18}")
_MAX = (1 << 63) - 1


def _require(ok):
    if not ok:
        raise ValueError("invalid camera check")


def _integer(n, low, high):
    _require(type(n) is int and low <= n <= high)


def _recording(fp):
    _require(type(fp) is str and _HEX.fullmatch(fp))


def _ticks(text):
    _require(type(text) is str and _DECIMAL.fullmatch(text))
    return int(text)


def _check_clip(clip):
    _require(type(clip) is dict and clip.keys() == set(_CLIP))
    _integer(clip["stream"], 0, 31)
    start, stop, pts = (_ticks(clip[k]) for k in ("startTicks", "stopTicks", "firstPts"))
    _require(0 <= start < stop <= _MAX and stop - start <= 600000)
    _require(-_MAX <= pts - start and pts + stop - start <= _MAX)
    _integer(clip["frames"], 1, min(1024, stop - start))


def query(body):
    _require(type(body) is dict and body.keys() == {"fingerprint", "clip", "offset"})
    _recording(body["fingerprint"])
    if body["clip"] is not None:
        _check_clip(body["clip"])
    _integer(body["offset"], 0, 2147483647)
    _require(body["offset"] % 20 == 0)


def validate(body):
    _require(type(body) is dict and body.keys() == {
        "fingerprint", "clip", "version", "answers", "observed", "sample", "restore"})
    _recording(body["fingerprint"])
    _check_clip(body["clip"])
    _integer(body["version"], 0, 10**12 - 1)
    _integer(body["restore"], 0, 10**12 - 1)
    source, answers = body["sample"], body["answers"]
    _require(type(answers) is dict and answers.keys() == set(_FIELDS))
    choices = _ANSWERS if body["restore"] else (*_ANSWERS, "keep")
    _require(all(type(a) is str and a in choices for a in answers.values()))
    motion = answers["shake"] in ("good", "adjust")
    _require(not motion or body["clip"]["frames"] > 1)
    if body["restore"]:
        _require(source is None and body["restore"] < body["version"] and body["observed"] is False)
    else:
        _require(type(source) is str and _ID.fullmatch(source) and body["observed"] is motion)
        _require(body["version"] or any(v in ("good", "adjust") for v in answers.values()))


def request_hash(archive, body):
    obj = dict(op="quality.save", archive=archive, body=body)
    raw = json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return hashlib.sha256(raw).hexdigest()


def _key(body):
    return (body["fingerprint"], *(body["clip"][k] for k in _CLIP))


class History:
    """One global revision per event. Never infer old conclusions from a nearby clip."""

    def __init__(self):
        self._by_recording = defaultdict(list)
        self._by_clip = defaultdict(list)
        self._versions = {}
        self._samples = set()

    def current(self, body):
        rows = self._by_clip.get(_key(body))
        return rows[-1]["version"] if rows else 0

    def append(self, body, rev):
        # Used for both the proposed write and a replay of an existing object.
        validate(body)
        key = _key(body)
        previous, restore = body["version"], body["restore"]
        _require(previous == self.current(body) and previous < rev and rev not in self._versions)
        last = self._versions.get(previous)
        if restore:
            source = self._versions.get(restore)
            _require(source is not None and source[0] == key)
            row = source[1]
            _require(row["answers"] == body["answers"])
            answers, origins = row["answers"].copy(), row["origins"].copy()
        else:
            _require(body["sample"] not in self._samples)
            answers = dict.fromkeys(_FIELDS, "unknown") if not last else last[1]["answers"].copy()
            origins = dict.fromkeys(_FIELDS, 0) if not last else last[1]["origins"].copy()
            for field, choice in body["answers"].items():
                if choice != "keep":
                    answers[field] = choice
                    origins[field] = rev if choice != "unknown" else 0
        _require(not last or answers != last[1]["answers"])
        entry = dict(clip=body["clip"].copy(), version=rev, previous=previous, restore=restore,
                     answers=answers, origins=origins, observed=body["observed"],
                     cameraVersion=None, courtVersion=None)
        self._by_recording[body["fingerprint"]].append(entry)
        self._by_clip[key].append(entry)
        self._versions[rev] = key, entry
        if not restore:
            self._samples.add(body["sample"])

    def page(self, body, supported):
        fp, offset = body["fingerprint"], body["offset"]
        rows = (self._by_recording.get(fp, []) if body["clip"] is None else
                self._by_clip.get(_key(body), []))
        end = max(0, len(rows) - offset)
        page = rows[max(0, end - 20):end][::-1]
        return dict(fingerprint=fp, supported=supported, total=len(rows), offset=offset, rows=deepcopy(page))

"""Manual search fields for one recording. No inference from filenames or player names."""
import base64
import re
import unicodedata

FIELDS = ("session", "opponent", "goal")
_FORBIDDEN = re.compile(r"[\x00-\x1f\x7f-\x9f\u061c\u200e\u200f\u2028-\u202e\u2066-\u2069\ud800-\udfff]")


def _require(ok):
    if not ok:
        raise ValueError("invalid recording fields")


def clean(values):
    _require(type(values) is dict and values.keys() == set(FIELDS))
    fields = {}
    for key in FIELDS:
        value = values[key]
        _require(type(value) is str and len(value) <= 80 and not _FORBIDDEN.search(value))
        fields[key] = value.strip()
    return fields


def from_wire(values):
    _require(type(values) is dict and values.keys() == set(FIELDS))
    decoded = {}
    for key, text in values.items():
        _require(type(text) is str and len(text) <= 428 and text.isascii())
        data = base64.b64decode(text, validate=True)
        _require(base64.b64encode(data).decode("ascii") == text)
        decoded[key] = data.decode("utf8")
    return clean(decoded)


def to_wire(values):
    _require(clean(values) == values)
    return {k: base64.b64encode(v.encode("utf8")).decode("ascii") for k, v in values.items()}


def _fold(text):
    return unicodedata.normalize("NFKC", text).casefold()


class Labels:
    """Replay annotations independently of import aliases, in global revision order."""

    def __init__(self):
        self._heads = {}

    def current(self, fp):
        return self._heads.get(fp, (0, dict.fromkeys(FIELDS, ""), None))

    def apply(self, fp, version, fields, revision):
        previous, old, _ = self.current(fp)
        _require(type(version) is int and version == previous and type(revision) is int
                 and version < revision < 10**12)
        updated = clean(fields)
        _require(updated == fields and updated != old)
        self._heads[fp] = revision, updated, old

    def page(self, recordings, offset, filters):
        _require(type(offset) is int and 0 <= offset <= 2147483647 and offset % 20 == 0)
        needles = {key: _fold(value) for key, value in clean(filters).items() if value}
        rows = []
        matched = 0
        for fp in reversed(recordings):
            version, fields, prior = self.current(fp)
            if any(text not in _fold(fields[key]) for key, text in needles.items()):
                continue
            if offset <= matched < offset + 20:
                record = recordings[fp]
                rows.append(dict(fingerprint=fp, name=record["name"], size=record["size"], mode=record["mode"],
                                 version=version, labels=fields.copy(), prior=None if prior is None else prior.copy()))
            matched += 1
        return dict(recordings=len(recordings), matched=matched, offset=offset, rows=rows)

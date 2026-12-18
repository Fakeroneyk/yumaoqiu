"""Read and validate a local archive. Only bootstrap and receipt recovery write in M0."""
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
from uuid import uuid4

import rl_files as files
from rl_wire import TOKEN, decode


_LIMIT = 1048576
_ID = re.compile(r"[0-9a-f]{32}")
_HASH = re.compile(r"[0-9a-f]{64}")
_NAME = re.compile(r"[0-9]{12}\.json")
_TEMP = re.compile(r"\.[0-9a-f]{32}\.tmp")
_LAYOUT = {"manifest.json", "commits", "receipts", "writer.lock"}


def _require(valid):
    if not valid:
        raise ValueError("invalid archive")


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _read_json(path):
    raw = files.read(path, _LIMIT)
    obj = decode(raw)
    _require(raw == _encode(obj))
    return obj, _digest(raw)


def _write_new(path, data):
    # Used only for never-before-published names.
    with path.open("xb") as output:
        output.write(data)
        output.flush()
        os.fsync(output.fileno())
    _require(files.read(path, len(data)) == data)


def _receipt(archive, rev, digest):
    return _encode({"archive": archive, "rev": rev, "sha256": digest})


def _initialize(root):
    # Publish the complete directory in one same-volume Windows rename.
    # A crash before publication leaves only unreferenced bootstrap files.
    stage = root.with_name(f".archive-{uuid4().hex}.new")
    stage.mkdir()
    with files.pin(stage):
        archive = uuid4().hex
        manifest = _encode({"archive": archive, "format": 1})
        _write_new(stage / "manifest.json", manifest)
        _write_new(stage / "writer.lock", b"\x00")
        state = {"archive": archive, "format": 1, "rev": 0, "parent": _digest(manifest),
                 "operation": "initialize", "recordings": []}
        first = _encode({"state": state, "sha256": _digest(_encode(state))})
        for kind, data in (("commits", first), ("receipts", _receipt(archive, 0, _digest(first)))):
            folder = stage / kind
            folder.mkdir()
            with files.pin(folder):
                _write_new(folder / "000000000000.json", data)
    try:
        stage.rename(root)
    except (FileExistsError, PermissionError):
        # A concurrent first launch may have published first. Only open the winner.
        # Never replace its archive or try to clean up ambiguous data.
        root.lstat()


def _names(directory):
    result = []
    for name in os.listdir(directory):
        if not _TEMP.fullmatch(name):
            _require(_NAME.fullmatch(name))
            result.append(name)
    result.sort()
    for rev, name in enumerate(result):
        _require(name == f"{rev:012}.json")
    return result


def _check_revision(envelope, archive, rev, parent):
    _require(envelope.keys() == {"state", "sha256"})
    state = envelope["state"]
    _require(isinstance(state, dict) and
             state.keys() == {"format", "archive", "rev", "operation", "recordings", "parent"})
    _require(_digest(_encode(state)) == envelope["sha256"] and state["parent"] == parent)
    _require(type(state["rev"]) is int and state["rev"] == rev and state["archive"] == archive)
    _require(type(state["format"]) is int and state["format"] == 1)
    _require(isinstance(state["operation"], str) and TOKEN.fullmatch(state["operation"]))
    media = state["recordings"]
    _require(isinstance(media, list))
    _require(all(isinstance(x, str) and _HASH.fullmatch(x) for x in media))
    _require(len(set(media)) == len(media))
    if rev == 0:
        _require(not media and state["operation"] == "initialize")
    return len(media)


class Archive:
    def __init__(self):
        self._pins = ExitStack()
        self._root = Path.cwd() / "archive"
        self._writer = None
        self._last = None

    def close(self):
        self._pins.close()

    def _open(self):
        root = self._root
        work = root.parent
        files.require_local(work)
        with ExitStack() as pins:
            for part in reversed(work.parents):
                if part != Path(work.anchor):
                    pins.enter_context(files.pin(part))
            pins.enter_context(files.pin(work))
            try:
                root.lstat()
            except FileNotFoundError:
                _initialize(root)
            pins.enter_context(files.pin(root))
            for kind in ("commits", "receipts"):
                pins.enter_context(files.pin(root / kind))
            self._writer = pins.enter_context(files.lease(root / "writer.lock"))
            self._pins = pins.pop_all()

    def status(self):
        if self._writer is None:
            self._open()
        root = self._root
        _require(set(os.listdir(root)) == _LAYOUT)
        meta, parent = _read_json(root / "manifest.json")
        _require(meta.keys() == {"archive", "format"})
        _require(type(meta["format"]) is int and meta["format"] == 1)
        archive = meta["archive"]
        _require(isinstance(archive, str) and _ID.fullmatch(archive))
        commits = _names(root / "commits")
        receipts = _names(root / "receipts")
        _require(commits and len(commits) - len(receipts) in (0, 1))
        if self._last:
            old_rev, _ = self._last
            _require(len(commits) > old_rev)
        for rev, name in enumerate(commits):
            row, digest = _read_json(root / "commits" / name)
            count = _check_revision(row, archive, rev, parent)
            if self._last and self._last[0] == rev:
                _require(digest == self._last[1])
            receipt = _receipt(archive, rev, digest)
            target = root / "receipts" / name
            if rev < len(receipts):
                _require(files.read(target, len(receipt)) == receipt)
            elif self._writer:
                # Only a fully validated final commit with a missing receipt is repairable.
                temp = target.with_name(f".{uuid4().hex}.tmp")
                _write_new(temp, receipt)
                temp.rename(target)
            parent = digest
        self._last = rev, digest
        return rev, {"archive": archive, "readOnly": not self._writer, "recordings": count}

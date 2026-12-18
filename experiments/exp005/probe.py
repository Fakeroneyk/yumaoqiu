"""Windows storage experiment for TASK-014. No application or media dependency."""
from contextlib import closing, contextmanager
from copy import deepcopy
import ctypes
from ctypes import wintypes
import errno
import hashlib
import json
import msvcrt
import os
import re
import shutil
import sqlite3
import stat
from uuid import uuid4


class Busy(Exception):
    pass


class Changed(Exception):
    pass


class Damaged(Exception):
    pass


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encode(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def ignore(phase):
    pass


IDENTITY = dict(source=digest(b"test input"), model=digest(b"weights R1"),
                algorithm="probe1", parameters=digest(b"profile 1"))
KEY = "match1/game1/rally1"
DURATION = 26 * 60 * 1000


def interval(n, duration=DURATION):
    if n < 1 or (n - 1) * 8000 >= duration:
        raise ValueError(n)
    return (n - 1) * 8000, min(duration, n * 8000)


def publish(directory, name, data, kind, hook):
    # Never reopen for update. Existing files remain available to pinned readers.
    tmp = directory / (uuid4().hex + ".tmp")
    middle = len(data) // 2
    with tmp.open("xb") as out:
        out.write(data[:middle])
        out.flush()
        hook(kind + "_half")
        out.write(data[middle:])
        out.flush()
        os.fsync(out.fileno())
    if tmp.read_bytes() != data:
        raise Damaged("temporary file")
    hook(kind + "_flushed")
    tmp.rename(directory / name)  # Same directory. On Windows fails if destination exists.
    hook(kind + "_published")


def latest(root):
    files = (root / "commits").iterdir()  # Keep directory access failures visible.
    return max((f for f in files if f.suffix == ".json"), default=None)


def load(root):
    head = latest(root)
    if head is None:
        return None
    try:
        item = json.loads(head.read_bytes())
        state = item["state"]
        if (item["sha256"] != digest(encode(state)) or state["format"] != 1
                or head.name != f"{state['rev']:012}.json"):
            raise Damaged("untrusted generation")
        return state
    except (KeyError, ValueError, TypeError) as exc:
        raise Damaged("manifest") from exc


def read(root, name):
    if not re.fullmatch(r"[0-9a-f]{32}-[0-9a-f]{64}\.json", name):
        raise Damaged("object name")
    path = root / "objects" / name
    if not plain(path):
        raise Damaged("object path")
    data = path.read_bytes()
    if digest(data) != name[33:97]:
        raise Damaged("checksum")
    return json.loads(data)


def scan(root, state, identity=IDENTITY):
    if identity != state["identity"]:
        raise Changed("verify source or start another run")
    refs = state["segments"]
    valid, gaps = {}, []
    high = max(map(int, refs), default=0)
    for n in range(1, high + 1):
        try:
            ref = refs[str(n)]
            obj = read(root, ref)
            if (obj["n"] != n or obj["bounds"] != list(interval(n))
                    or obj["identity"] != identity
                    or any(valid.get(dep) != sha for dep, sha in obj["deps"].items())):
                raise Damaged("segment")
            valid[str(n)] = digest(encode(obj))
        except (Damaged, FileNotFoundError, KeyError):
            gaps.append(n)
    prefix = gaps[0] - 1 if gaps else high
    return dict(total=(DURATION + 7999) // 8000, prefix=prefix, resume_ms=min(prefix * 8000, DURATION),
                reuse=len(valid), repair=gaps)


def project(root, state):
    # The two observations refer to one confirmed rally. One adopted version only.
    binding = read(root, state["selection"])
    version = binding["version"]
    candidates = read(root, state["runs"][version])
    edits = state["edits"]
    prev = None
    for ref in edits:
        decision = read(root, ref)
        if decision["previous"] != prev or decision["key"] != KEY:
            raise Damaged("broken edit chain")
        prev = ref
    start, end = candidates[binding["part"]]
    if not start <= decision["anchor"] < end:
        raise Damaged("unbound edit")
    side = decision["winner"]
    return dict(rev=state["rev"], version=version, revisions=len(edits),
                points=[int(side == "home"), int(side == "away")],
                key=decision["key"], evidence=decision["observations"])


@contextmanager
def writer(root, hook=ignore):
    root.mkdir(exist_ok=True)
    with (root / "writer.lock").open("a+b") as fd:
        fd.seek(0)
        try:
            msvcrt.locking(fd.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            if exc.errno != errno.EACCES:
                raise
            raise Busy("read-only") from exc
        try:
            for sub in ("objects", "commits"):
                (root / sub).mkdir(exist_ok=True)
            yield Writer(root, hook, fd)
        finally:
            msvcrt.locking(fd.fileno(), msvcrt.LK_UNLCK, 1)


class Writer:
    def __init__(self, root, hook, fd):
        self.root, self.hook, self.fd = root, hook, fd
        self.state = load(root)
        if self.state is not None:
            project(root, self.state)  # An edit fault blocks writes, unlike a repairable segment.

    def _put(self, obj):
        if self.fd.closed:
            raise Busy()
        data = encode(obj)
        name = f"{uuid4().hex}-{digest(data)}.json"
        publish(self.root / "objects", name, data, "object", self.hook)
        return name

    def _commit(self, new):
        if self.fd.closed:
            raise Busy()
        new["rev"] = 1 if self.state is None else self.state["rev"] + 1
        project(self.root, new)
        envelope = dict(state=new, sha256=digest(encode(new)))
        publish(self.root / "commits", f"{new['rev']:012}.json",
                encode(envelope), "manifest", self.hook)
        self.state = new

    def initialize(self):
        if self.state is not None:
            raise Changed()
        runs = dict(R1=self._put(dict(whole=[0, 16000])),
                    R2=self._put(dict(left=[0, 8000], right=[8000, 16000])))
        mark = dict(key=KEY, winner="home", anchor=8000, previous=None,
                    observations=[["camA", 8000], ["camB", 8030]])
        self._commit(dict(format=1, runs=runs, identity=IDENTITY, status="running", commands={},
                          selection=self._put(dict(version="R1", part="whole")),
                          edits=[self._put(mark)], segments={}))

    def segment(self, n, dependencies=(), payload="observations", *, expected):
        new = deepcopy(self.state)
        refs = new["segments"]
        if expected != new["rev"] or new["status"] != "running" or any(k >= n for k in dependencies):
            raise Changed()
        deps = {str(k): digest(encode(read(self.root, refs[str(k)]))) for k in dependencies}
        refs[str(n)] = self._put(dict(n=n, bounds=interval(n), identity=new["identity"],
                                      deps=deps, payload=payload))
        self._commit(new)

    def command(self, action, expected, op, confirm=False):
        new = deepcopy(self.state)
        request = [action, expected, confirm]
        if op in new["commands"]:
            if new["commands"][op] != request:
                raise Changed("reused id")
            return
        transitions = {("running", "pause"): "paused", ("paused", "resume"): "running",
                       ("running", "end"): "ended", ("paused", "end"): "ended"}
        key = (new["status"], action)
        if new["rev"] != expected or key not in transitions or (action == "end" and not confirm):
            raise Changed("expired or invalid")
        new["commands"][op] = request
        new["status"] = transitions[key]
        self._commit(new)

    def edit(self, side):
        new = deepcopy(self.state)
        prev = new["edits"][-1]
        mark = read(self.root, prev)
        mark.update(winner=side, previous=prev)
        new["edits"].append(self._put(mark))
        self._commit(new)

    def adopt(self, version, part):
        new = deepcopy(self.state)
        candidates = read(self.root, new["runs"][version])
        anchor = read(self.root, new["edits"][-1])["anchor"]
        if part not in candidates or not candidates[part][0] <= anchor < candidates[part][1]:
            raise Changed("manual rebind required")
        new["selection"] = self._put(dict(version=version, part=part))
        self._commit(new)

    def snapshot(self, destination, expected, fault=ignore):
        # Only an archive this experiment created. No user-supplied import paths.
        state = self.state
        if self.fd.closed or expected != state["rev"]:
            raise Changed("preview again")
        stage = destination.with_name("pending-" + uuid4().hex)
        for name in ("objects", "commits"):
            (stage / name).mkdir(parents=True)
        objects = [state["selection"], *state["runs"].values(),
                   *state["edits"], *state["segments"].values()]
        for name in objects:
            read(self.root, name)
            shutil.copyfile(self.root / "objects" / name, stage / "objects" / name)
        manifest = latest(self.root)
        shutil.copyfile(manifest, stage / "commits" / manifest.name)
        fault(stage)
        for name in objects:
            read(stage, name)
        if load(stage) != state or scan(stage, state)["repair"]:
            raise Damaged("snapshot verification")
        if destination.exists():
            destination = destination.with_name("restored-" + uuid4().hex)
        return stage.rename(destination)


def cached(root):
    path = root / "index.sqlite"
    if not path.is_file():
        return None
    with closing(sqlite3.connect(path)) as db:
        row = db.execute("SELECT payload FROM summary WHERE id=1").fetchone()
        return json.loads(row[0]) if row else None


def lookup(root):
    state = load(root)
    try:
        candidate = cached(root)
    except (sqlite3.DatabaseError, ValueError):
        candidate = None
    truth = project(root, state)
    return candidate if candidate == truth else truth


def rebuild(root, state, hook=ignore):
    view = project(root, state)
    index = root / "index.sqlite"
    if index.exists():
        try:
            cached(root)
        except (sqlite3.DatabaseError, ValueError):
            index.rename(root / f"quarantine-{uuid4().hex}.sqlite")
    with closing(sqlite3.connect(index)) as db:
        db.execute("CREATE TABLE IF NOT EXISTS summary(id INTEGER PRIMARY KEY, payload BLOB)")
        db.execute("INSERT OR REPLACE INTO summary VALUES (1, ?)", (encode(view),))
        hook("index_open")
        db.commit()
        hook("index_committed")
    return cached(root)


def plain(path):
    info = path.lstat()
    return (stat.S_ISREG(info.st_mode) and info.st_nlink == 1
            and not info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def fingerprint(path):
    # FILE_SHARE_READ only. Keep the handle while hashing, never truncate or create.
    dll = ctypes.WinDLL("kernel32", use_last_error=True)
    open_existing = dll.CreateFileW
    open_existing.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                              wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    open_existing.restype = wintypes.HANDLE
    handle = open_existing(str(path), 0x80000000, 1, None, 3, 0x80, None)
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except OSError:
        dll.CloseHandle(wintypes.HANDLE(handle))
        raise
    with os.fdopen(fd, "rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def expired(cache, catalog, now):
    selected = {}
    for name, kind in catalog.items():
        if kind not in ("thumbnail", "frame", "preview") or not re.fullmatch("[a-z]+", name):
            continue
        path = cache / name
        if not path.exists() or not plain(path):
            continue
        stamp = path.stat().st_mtime_ns
        if now - stamp >= 7 * 86400 * 10**9:
            selected[name] = (stamp, digest(path.read_bytes()))
    return selected


def retire(cache, catalog, plan, now):
    # Reversible isolation inside the test run. Nothing is deleted.
    moved = []
    for name, observed in expired(cache, catalog, now).items():
        if plan.get(name) != observed:
            continue
        try:
            (cache / name).rename(cache / (name + ".retired"))
        except PermissionError:
            continue
        moved.append(name)
    return moved

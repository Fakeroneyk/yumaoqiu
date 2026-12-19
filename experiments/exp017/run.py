"""EXP-017. Compare two existing FFprobe projections with one combined query."""
from contextlib import ExitStack, contextmanager
from copy import deepcopy
from dataclasses import asdict
from fractions import Fraction
from io import BytesIO
from pathlib import Path
import re
from types import SimpleNamespace
import sys
import tempfile
from time import perf_counter_ns as now

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/session"))
import test_media as fixtures
import test_sound
from experiments.exp015 import run as suite
from experiments.exp015.run import h, require
from experiments.exp016 import test_scans
from experiments.exp017 import union
from rl_clip import preview, sound
from rl_session.tools import locked
from rl_wire import decode


AREA = ROOT / ".local/exp017"
SOURCES = {
    "av": dict(order="av"), "va": {}, "silent": dict(order="v"),
    "mono": dict(rate=44100, channels=1), "vv": dict(order="vv"), "audio": dict(order="a"),
    "vaa": dict(order="vaa"), "rate": dict(rate=32000),
    "delay": dict(delay=2048), "edit": dict(edit=False), "aspect": None, "cover": None,
}
WINDOWS = {"va": ("present", 0, 9), "silent": ("absent", 0, 9), "av": ("empty", 40, 49)}
ORDERS = (("separate", "combined"), ("combined", "separate"), ("separate", "combined"))
ARGS = {"profile": preview._STREAMS, "sound": sound._INFO, "combined": union.ARGS}
MEDIA = "954877ddfe654ad5528c67e17e97f303a6fb5a119c3105aee0c102fd92e4f3ce"
INDEX = "b4e15347708837a5d326bb028cba5ad3d32581584e8d18fad03eeffe53d439d2"
RESPONSES = "f37d88a05bdba1fb3968f904fb428bb676a0b1f9e7bd283fdee812fa1f888eb5"


def config():
    setup = test_scans.config()
    require(Path(test_sound.__file__).resolve() == ROOT / "tests/clip/test_sound.py", "audio fixture")
    for p in [Path(test_sound.__file__).resolve(), *sorted((ROOT / "experiments/exp017").glob("*.py"))]:
        setup["inputs"][p.relative_to(ROOT).as_posix()] = suite.digest(p)
    setup.update(task="017L-l03", metadata=ARGS, orders=[list(order) for order in ORDERS],
                 fixtures=SOURCES, covered_by=h.MANIFEST)
    return setup


@contextmanager
def workspace():
    h.files.require_local(AREA)
    with ExitStack() as stack:
        for folder in (*reversed(AREA.parents), AREA):
            if folder == Path(AREA.anchor):
                continue
            if folder in (AREA.parent, AREA):
                folder.mkdir(exist_ok=True)
            stack.enter_context(h.files.pin(folder))
        folder = Path(tempfile.mkdtemp(dir=AREA))
        stack.enter_context(h.files.pin(folder))
        print(folder.name, flush=True)
        yield folder


@contextmanager
def source_case(name, folder):
    if name == "cover":
        with ExitStack() as stack:
            base, cases = h.fixtures(stack)
            item = cases["hevc"]
            source = stack.enter_context(h.locked(base / item["path"]))
            require(h.digest(source) == item["sha256"], "cover fixture")
            yield source, item["sha256"]
    elif name == "aspect":
        with fixtures.old.generated(folder, wide=True, odd=True) as source:
            yield source, h.digest(source)
    else:
        with test_sound._make(folder, **SOURCES[name]) as case:
            yield case


def outcome(function):
    try:
        return dict(code="OK", result=function())
    except h.media.IngestError as exc:
        require((exc.code, exc.hint) == ("INVALID", "format"), "unexpected tool or identity error")
        return dict(code=exc.code, hint=exc.hint)


def unpack(size, track):
    return dict(size=list(size), track=asdict(track) if track else None)


def scan_source(tools, source, key, index):
    size = preview._profile(source, index, h.never, tools=tools)
    fitted = preview._fit(*size)
    track = sound._scan(source, key, h.never, tools.run)
    return dict(**unpack(size, track), fitted=list(fitted))


def decoded(pair, index, key, output):
    return unpack(*union.validate(pair, index, key, output=output))


def measure(tools, source, index, key, output, data):
    # Always make both legacy calls for diagnostics, even when the active
    # product would stop at the very first error. Time only the child calls.
    for turn, order in enumerate(ORDERS, 1):
        for mode in order:
            trial = dict(turn=turn, mode=mode, calls=[])
            data["trials"].append(trial)

            def query(name, args, handle, parse, cancelled):
                field, = [k for k, v in ARGS.items() if args == v]
                require(name == "ffprobe.exe" and handle is source and cancelled is h.never, "query")
                start = now()
                raw = tools.run(name, args, handle, lambda pipe: pipe.read(65537), cancelled)
                elapsed = now() - start
                require(elapsed > 0 and 0 < len(raw) <= 65536, "capture")
                sha = fixtures.sha(raw)
                trial["calls"].append(dict(field=field, ns=elapsed, sha256=sha, length=len(raw)))
                require(data["raw"].setdefault(field, raw.decode()) == raw.decode(), "unstable metadata")
                return parse(BytesIO(raw))

            if mode == "separate":
                pair = tuple(query("ffprobe.exe", ARGS[k], source, lambda pipe: pipe.read(65537), h.never)
                             for k in ("profile", "sound"))
            else:
                pair = union.acquire(query, source, h.never)
            trial["projection"] = [fixtures.sha(suite.encoded(decode(raw))) for raw in pair]
            trial["metadata"] = outcome(lambda: decoded(pair, index, key, output)) if index else None


def compare(name, tools, stream, key, cases, clip=None):
    before = fixtures.identity(stream)
    require(before[1] == key and not stream.writable(), "input fingerprint")
    data = cases[name] = dict(key=key, raw={}, trials=[])
    output = clip is not None
    with ExitStack() as stack:
        try:
            video = stack.enter_context(h.reader._open_video(stream, key, h.never, tools))
        except h.media.IngestError as exc:
            require(name in ("vv", "audio") and (exc.code, exc.hint) == ("INVALID", "format"),
                    "unexpected main selector result")
            index = None
            data.update(index=None, complete=dict(code=exc.code, hint=exc.hint))
        else:
            index = video.index
            data["index"] = dict(stream=index.stream, base=str(index.time_base), frames=len(index))
            if not output:
                data["complete"] = outcome(lambda: scan_source(tools, stream, key, index))
            else:
                size = preview._profile(stream, index, h.never, output=True, tools=tools)
                require(clip.fingerprint == key and clip.stream is stream and
                        clip.mapping.preview.fingerprint == index.fingerprint, "wrong clip")
                sound._verify(stream, key, clip.audio, h.never, tools.run)
                data["complete"] = dict(code="OK", result=dict(
                    size=list(size), samples=clip.audio.count, status=clip.audio.status))
        measure(tools, stream, index, key, output, data)
    require(fixtures.identity(stream) == before, "input changed")
    return index


def exercise(folder, cases):
    with locked(h.never) as tools:
        for name in SOURCES:
            with source_case(name, folder) as (source, key):
                index = compare(name, tools, source, key, cases)
                if name in WINDOWS:
                    status, a, b = WINDOWS[name]
                    with preview.open_preview(source, key, index.key_at(a), index.key_at(b),
                                              folder, h.never) as clip:
                        require(clip.audio.status == status, "planned window")
                        compare(status, tools, clip.stream, clip.fingerprint, cases, clip)
                require(h.digest(source) == key, "changed source")
            require(not list(folder.iterdir()), "residual media")
            print(name, cases[name]["complete"]["code"], flush=True)


def verify_case(name, data):
    key = data["key"]
    require(type(key) is str and re.fullmatch("[0-9a-f]{64}", key), "digest")
    output = name not in SOURCES
    selector_rejected = name in ("audio", "vv")
    bad = selector_rejected or name in ("vaa", "rate", "delay", "edit", "aspect")
    require((data["index"] is None) == selector_rejected, "selector")
    raw = {k: v.encode() for k, v in data["raw"].items()}
    require(raw.keys() == ARGS.keys(), "all responses")
    require(all(0 < len(value) <= 65536 for value in raw.values()), "response size")
    original = raw["profile"], raw["sound"]
    merged = union.split(raw["combined"])
    exact = [suite.encoded(decode(r)) for r in original]
    require(exact == [suite.encoded(decode(r)) for r in merged], "different projection")
    reference = [fixtures.sha(r) for r in exact]
    spec = data["index"]
    if selector_rejected:
        meta = None
    else:
        require(type(spec["frames"]) is int and spec["frames"] > 0 and
                type(spec["stream"]) is int and spec["stream"] == int(name == "av") and
                spec["base"] == ("1/120000" if output else "1/60000"), "index fields")
        index = SimpleNamespace(stream=spec["stream"], time_base=Fraction(spec["base"]))
        meta = outcome(lambda: decoded(original, index, key, output))
        require(suite.encoded(meta) == suite.encoded(outcome(lambda: decoded(merged, index, key, output))),
                "metadata mismatch")
        require(meta["code"] == ("INVALID" if bad else "OK"), "unexpected metadata outcome")
    complete = data["complete"]
    if bad:
        require(complete == dict(code="INVALID", hint="format"), "missing refusal")
    else:
        require(complete["code"] == "OK", "full check")
        result, info = complete["result"], meta["result"]
        require(suite.encoded(result["size"]) == suite.encoded(info["size"]), "size mismatch")
        if output:
            expected = {"present": 96000, "empty": 0, "absent": None}[name]
            require(result["status"] == name and type(result["samples"]) is type(expected)
                    and result["samples"] == expected and spec["frames"] == 10, "window")
            if expected:
                track = dict(fingerprint=key, stream=1, rate=48000, channels=2, start=0, samples=expected)
                require(suite.encoded(info["track"]) == suite.encoded(track), "output track")
            else:
                require(info["track"] is None, "unexpected audio")
        else:
            require(suite.encoded(result["track"]) == suite.encoded(info["track"])
                    and suite.encoded(result["fitted"]) == suite.encoded(list(preview._fit(*info["size"]))),
                    "source metadata")
    schedule = [(n, mode) for n, order in enumerate(ORDERS, 1) for mode in order]
    require(len(data["trials"]) == len(schedule), "trial count")
    ns = {"separate": [], "combined": []}
    for trial, (turn, mode) in zip(data["trials"], schedule, strict=True):
        require(type(trial["turn"]) is int and trial["turn"] == turn and trial["mode"] == mode, "order")
        require(trial["projection"] == reference and suite.encoded(trial["metadata"]) == suite.encoded(meta),
                "measurement mismatch")
        expected_calls = ["profile", "sound"] if mode == "separate" else ["combined"]
        require([c["field"] for c in trial["calls"]] == expected_calls, "process list")
        for call in trial["calls"]:
            payload = raw[call["field"]]
            require(call["sha256"] == fixtures.sha(payload)
                    and type(call["length"]) is int and call["length"] == len(payload)
                    and type(call["ns"]) is int and 0 < call["ns"] < 21600 * 10**9, "measurement")
        ns[mode].append(sum(c["ns"] for c in trial["calls"]))
    return dict(key=key, index=spec, complete=complete, metadata=meta, ns=ns,
                median_ns={k: sorted(v)[1] for k, v in ns.items()},
                response_sha256={k: fixtures.sha(v) for k, v in raw.items()})


def verify(cases):
    required = list(SOURCES) + [v[0] for v in WINDOWS.values()]
    require(set(cases) == set(required), "case set")
    require(fixtures.sha(suite.encoded({k: v["key"] for k, v in cases.items()})) == MEDIA, "media")
    require(fixtures.sha(suite.encoded({k: v["index"] for k, v in cases.items()})) == INDEX, "index")
    summary = {name: verify_case(name, cases[name]) for name in required}
    require(len(set(data["key"] for data in summary.values())) == len(required), "fixture identities")
    # Both previous captures agree on the association, including negative cases
    # where checking only INVALID would allow two different causes to trade places.
    bindings = {name: dict(key=v["key"], index=v["index"], raw=v["response_sha256"])
                for name, v in summary.items()}
    require(fixtures.sha(suite.encoded(bindings)) == RESPONSES, "response identity")
    return summary


def _transfer(cases, a, b, swap):
    fields = ["trials", "raw"]
    if a == "silent":
        fields.append("complete")
    for key in fields:
        original = cases[a][key]
        cases[a][key] = deepcopy(cases[b][key])
        if swap:
            cases[b][key] = original


def _oversize(cases, name, field):
    data = cases[name]
    raw = data["raw"][field].encode().ljust(65537)
    data["raw"][field] = raw.decode()
    for trial in data["trials"]:
        for call in trial["calls"]:
            if call["field"] == field:
                call.update(length=len(raw), sha256=fixtures.sha(raw))


def controls(cases):
    changes = {
        "missing": lambda c: c.pop("av"),
        "order": lambda c: c["va"]["trials"].reverse(),
        "trial": lambda c: c["va"]["trials"].pop(),
        "call": lambda c: c["va"]["trials"][0]["calls"].pop(),
        "ns": lambda c: c["va"]["trials"][0]["calls"][0].update(ns=0),
        "boolean": lambda c: c["va"]["trials"][0]["calls"][1].update(ns=True),
        "hash": lambda c: c["va"]["trials"][1]["calls"][0].update(sha256="0" * 64),
        "projection": lambda c: c["va"]["trials"][2]["projection"].reverse(),
        "outcome": lambda c: c["va"]["trials"][3]["metadata"].update(code="INVALID"),
        "key": lambda c: c["va"].update(key=c["silent"]["key"]),
        "invalid": lambda c: c["rate"]["complete"].update(code="OK"),
        "empty": lambda c: c["empty"]["complete"]["result"].update(samples=1),
        "absent_zero": lambda c: c["absent"]["complete"]["result"].update(samples=0),
        "empty_null": lambda c: c["empty"]["complete"]["result"].update(samples=None),
        "empty_boolean": lambda c: c["empty"]["complete"]["result"].update(samples=False),
        "wrong_status": lambda c: c["absent"]["complete"]["result"].update(status="empty"),
        "present_short": lambda c: c["present"]["complete"]["result"].update(samples=95999),
        "index": lambda c: c["audio"].update(index=c["va"]["index"]),
        "body": lambda c: c["va"]["raw"].update(combined=c["av"]["raw"]["combined"]),
    }
    for a, b in (("rate", "delay"), ("audio", "vv"), ("vaa", "edit"), ("silent", "cover")):
        for swap in (True, False):
            label = ("swap_" if swap else "copy_") + a + "_" + b
            changes[label] = lambda c, x=a, y=b, s=swap: _transfer(c, x, y, s)
    for case in ("rate", "delay", "audio", "vv", "vaa", "edit", "aspect"):
        for field in ("profile", "sound"):
            label = "long_" + case + "_" + field
            changes[label] = lambda c, x=case, y=field: _oversize(c, x, y)
    for name, change in changes.items():
        damaged = deepcopy(cases)
        change(damaged)
        try:
            verify(damaged)
        except ValueError as error:
            if name.startswith(("copy_", "swap_")):
                require(str(error) == "response identity", "unexpected rejection")
            if name.startswith("long_"):
                require(str(error) == "response size", "unexpected size rejection")
            continue
        raise ValueError("missed " + name)
    return list(changes)


def main():
    require(len(sys.argv) == 1, "no arguments")
    with workspace() as folder:
        report = dict(task="017L-l03", synthetic=True, passed=False, cases={})
        try:
            report["config"] = config()
            exercise(folder, report["cases"])
            report["summary"] = verify(report["cases"])
            report["controls"] = controls(report["cases"])
            report["stable"] = suite.encoded(report["config"]) == suite.encoded(config())
            report["residue"] = len(list(folder.iterdir()))
            require(report["stable"] and report["residue"] == 0, "inputs or residuals")
            report["passed"] = True
        except Exception as exc:
            report.update(error=type(exc).__name__)
            if isinstance(exc, h.media.IngestError):
                report.update(code=exc.code, hint=exc.hint)
            raise
        finally:
            print("result", suite.publish(folder / "result.json", report), flush=True)


if __name__ == "__main__":
    main()

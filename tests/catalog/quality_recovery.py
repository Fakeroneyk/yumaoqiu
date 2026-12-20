"""Exact local evidence checks for the isolated recovery pipe. No application imports."""
from base64 import b64encode
from hashlib import sha256
import json
import stat


def check_change(before, after, *, added=None, removed=()):
    added = added or {}
    assert not (before.keys() & added.keys())
    assert set(removed) <= before.keys()
    assert after == {k: v for k, v in before.items() if k not in removed} | added


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def digest(value):
    return sha256(canonical(value)).hexdigest()


def check_status_reply(reply, archive, rev, count, reader):
    # The underlying Pipe has already matched the correlation ID.
    expected = dict(id=reply["id"], ok=True, rev=rev,
                    result=dict(archive=archive, readOnly=reader, recordings=count))
    assert canonical(reply) == canonical(expected)


def check_transfer(before, after, archive, token, item):
    # A changed archive alone is not proof of the intended transaction.
    # Bind both the complete file delta and its bytes to the current request.
    quality = digest(item)
    fp = item["fingerprint"]
    state = dict(archive=archive, rev=44, parent=before["archive/commits/000000000043.json"],
                 format=4, operation=token, fingerprint=fp, quality=quality,
                 request=digest(dict(op="quality.save", archive=archive, body=item)))
    commit = digest(dict(state=state, sha256=digest(state)))
    receipt = digest(dict(archive=archive, rev=44, sha256=commit))
    check_change(before, after, added={
        "archive/commits/000000000044.json": commit,
        "archive/receipts/000000000044.json": receipt,
        f"archive/videos/{fp}/quality/{quality}.json": quality,
    })


def exchange_log(action, mode, reader, code, output, request, previous=None):
    """Check the entire console transcript, including command order and exact exit."""
    assert request.endswith(b"\n") and type(reader) is bool and type(code) is int

    def lookup(raw):
        assert raw.count(b'"op":"quality.save"') == 1
        wire = raw.replace(b'"op":"quality.save"', b'"op":"quality.lookup"', 1)
        return "enter lookup " + sha256(wire).hexdigest()

    if action in ("before", "reply"):
        assert mode == "transfer" and not reader and previous and previous != request
        assert code == (73 if action == "before" else 74)
        events = [lookup(previous), "done lookup absent"]
        if action == "reply":
            events.extend(["enter save " + sha256(request).hexdigest(), "done save saved"])
        terminal = "cut " + action
    else:
        assert action == "trace" and previous is None and code == 0
        assert mode in ("incomplete", "absent", "restored", "hold-absent", "hold-saved")
        assert mode != "incomplete" or reader
        assert not mode.startswith("hold-") or not reader
        state = "failed" if mode == "incomplete" else "absent" if mode.endswith("absent") else "saved"
        events = [lookup(request), "done lookup " + state]
        terminal = "ok"
    refusals = ["rejected Acknowledge"] if reader else []
    body = ["request " + b64encode(request).decode("ascii"), terminal]
    # Never include the transcript or its payload in a failure message or report.
    expected = ("\r\n".join(events + refusals + body) + "\r\n").encode("ascii")
    assert output == expected
    return events


def validate_pending(header, previous, request, file_id, active_id, data, witness):
    prefix = header + bytes.fromhex(previous) + request
    assert data == prefix + sha256(file_id + prefix).digest()
    assert witness == sha256(b"RLA1" + active_id + data).digest()


def identity(path, *, folder=False):
    # On local NTFS these are the same volume serial and 64-bit file index
    # used by QualityPending's GetFileInformationByHandle. Keep them local.
    info = path.lstat()
    assert not info.st_file_attributes & (stat.FILE_ATTRIBUTE_REPARSE_POINT | stat.FILE_ATTRIBUTE_OFFLINE | 0x440000)
    if folder:
        assert stat.S_ISDIR(info.st_mode)
    else:
        assert stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    assert 0 < info.st_ino < 2**64
    return f"{info.st_dev & 0xffffffff:08X}{info.st_ino:016X}".encode("ascii")


def evidence(work, archive, previous, request):
    folder = work / "quality-pending"
    pending = folder / (archive + ".pending")
    active = work / ("quality-pending-" + archive + ".active")
    assert not pending.with_suffix(".stage").exists()
    file_id = identity(work, folder=True) + identity(folder, folder=True) + identity(pending)
    active_id = identity(active)
    header = b"RLQ3" + archive.encode("ascii") + (2).to_bytes(4, "little")
    data, witness = pending.read_bytes(), active.read_bytes()
    validate_pending(header, previous, request, file_id, active_id, data, witness)
    return dict(predecessor=previous, pending=sha256(data).hexdigest(), witness=sha256(witness).hexdigest(),
                request=sha256(request).hexdigest())

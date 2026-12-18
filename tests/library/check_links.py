"""Optional TEST-109A NTFS checks. Every file and link stays inside a new test directory."""
from contextlib import chdir, closing
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import _winapi

if not __debug__ or sys.platform != "win32":
    raise RuntimeError("Windows assertions required")

PROJECT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT / "src/core"))
import rl_archive
import rl_library


def verify(case, area):
    work = area / case
    work.mkdir()
    incoming = work / "staging" / ("f" * 64)
    incoming.mkdir(parents=True)
    external = area / ("target-" + case)
    external.mkdir()
    source = external / "sample.mp4"
    data = b"TEST-109A no user media"
    source.write_bytes(data)
    fp = hashlib.sha256(data).hexdigest()
    staged = incoming / "source.part"
    item = dict(name=source.name, source=str(source), mode="managed", fingerprint=fp,
                size=len(data), staged=str(staged))
    with chdir(work), closing(rl_archive.Archive()) as db:
        archive = db.status()[1]["archive"]
        if case == "linked-part":
            os.link(source, staged)
        else:
            staged.write_bytes(data)
        if case == "linked-target":
            dest = work / "archive" / "videos" / fp
            dest.mkdir(parents=True)
            os.link(source, dest / "source.mp4")
        if case == "linked-folder":
            _winapi.CreateJunction(str(external), str(work / "archive" / "videos"))
        if case == "linked-mapping":
            _winapi.CreateJunction(str(external), str(work / "origins"))
        if case == "linked-stage":
            original = work / "staging"
            replacement = external / "swap"
            original.rename(replacement)
            _winapi.CreateJunction(str(replacement), str(original))
        try:
            db.library_commit(archive, 0, "a" * 32, "b" * 64, item, lambda: False)
        except rl_library.LibraryError as fault:
            assert fault.code == "DENIED"
        else:
            raise AssertionError(case)
        assert source.read_bytes() == data
        assert {f.name for f in external.iterdir()} == ({"sample.mp4", "swap"}
                                                       if case == "linked-stage" else {"sample.mp4"})
        assert all(not (work / "archive" / sub / "000000000001.json").exists()
                   for sub in ("commits", "receipts"))


def main():
    base = PROJECT / ".local/109a-library"
    base.mkdir(parents=True, exist_ok=True)
    area = Path(tempfile.mkdtemp(prefix="links-", dir=base))
    cases = ["linked-part", "linked-target", "linked-folder", "linked-mapping", "linked-stage"]
    evidence = dict(cases={}, completed=False)
    print(area.name, flush=True)
    try:
        for case in cases:
            evidence["cases"][case] = False
            verify(case, area)
            evidence["cases"][case] = True
            print(case, "OK", flush=True)
        evidence["completed"] = True
    finally:
        with (area / "result.json").open("x", encoding="utf8", newline="\n") as out:
            json.dump(evidence, out, indent=2)


if __name__ == "__main__":
    main()
